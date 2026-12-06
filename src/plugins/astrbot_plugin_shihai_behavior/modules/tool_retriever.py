# -*- coding: utf-8 -*-
"""意图感知的动态工具检索（Tool RAG）。

动机（一手数据，scripts/analyze_token_usage.py + [p1] 日志）：
  全量 72 个工具 schema 约 31k 字符，静态 CORE_TOOLS 裁剪后仍常驻 36 个、约 17k
  字符，且不看这轮聊什么——聊哲学时也带着 cover_song / post_douyin 等无关工具。

机制（对标 RAG-MCP arXiv:2505.03275、ITR arXiv:2602.17046）：
  把每个工具的 name+description 做语义向量（百炼 text-embedding-v4，只建一次并
  落盘缓存），每轮用当前消息做 query，按"语义余弦 + 词面命中"混合打分，只保留
  top-k 与少量常驻兜底工具。被裁工具仍在注册表，能力不丢，只是不进本轮 prompt。

只做计算与缓存，不直接改 req；裁剪动作由调用方（toolbox）执行，便于先 shadow
验证准确率再切换。
"""

from __future__ import annotations

import json
import math
import os
import re
from typing import Any, Iterable

import aiohttp

from astrbot import logger

from . import tool_families as families

EMBED_MODEL = "text-embedding-v4"
# 无论检索结果如何都保留的基础工具：主动表达、记忆/逐字回查、自发记事。
# weather 两个是**证据驱动**加进来的：实测 data_v4.db 与日志里既没有真实天气问句、
# get_weather_meme 也 0 次真实调用，无法证明「web_search 能无损兜底天气」，
# 而这两条 schema 很便宜（约 60 token），宁可常驻也不赌等价性。
# 会话级粘滞集上限。原设 44（全量 71 的 62%），为的是少触发重建；但 44 意味着
# 工具集能一路滚回 17k 字符，把动态裁剪省下的全还回去。2026-11-15 收到 20：
# 固定 6 + 检索 10 + 族展开封顶 4 = 20，正是"只留固定几个、其余按需"的口径。
# ⚠ 2026-11-20 再改：RESIDENT 扩到 28 个（见下方 RESIDENT_TOOLS），20 会把第 21 个
# 之后的常驻工具（qq_post_feed 等）直接截掉，也会让"prev 超限 → 整体换"分支每轮触发。
# 现取 32：够装 28 个常驻 + 族展开余量，又远小于全量 51，仍能挡住失控膨胀。
STICKY_MAX = 32
MAX_TOOLSET = 32

# 工作集最短保持轮数：这期间即使 top-1 换人也不整体换集（除非置信度够高）。
# 一次换集 = 工具块整段重写 = 其后全部历史前缀作废，代价 7k~20k token 全价。
MIN_HOLD_ROUNDS = 6
# 允许立刻换集的最低 top-1 分数（语义+字面加权后的 0~1 值）。
# 0.55 的取法：同分表里「真话题迁移」的 top-1 普遍 ≥0.6，
# 「上一轮的残留词」多在 0.3~0.5 区间；卡在中间即"明确换话题才换"。
SWITCH_MIN_SCORE = 0.55

# 换集时最多"尾部追加"几个新工具（2026-11-20）。
# 原来只有两种结局：原样复用，或整体换成本轮 keep。整体换会把工具块从头重排，
# 排在 messages 之前的这一整块一变，后面几十 k 历史全部按未命中重算。
# 实测 492 轮里相邻两次 keep 相同 122 次、不同 118 次（50.6% 在抖），
# 命中率只有 21.3%；而 11-11 用静态固定集时是 89.6%。
# 所以真换话题时也尽量"只在一段尾部追加、前面逐字不动"：前缀里前面那一大段
# 保持命中，只有新增的这 1~2 个工具按全价算。到 STICKY_MAX 才真的整体换。
STICKY_APPEND = 2


RESIDENT_ORDER = (
    # ---- 2026-11-20 扩容：从「6 个常驻 + 检索补」改成「一次给全真在用的」----
    # 依据（tools/_fixed_set_math.py）：
    #   · 动态 19 个、集合每轮变 → 命中 21.3%，工具块 1.61 元/天
    #   · 固定 26 个、集合不变 → 命中 89.6%（11-11 静态 CORE_TOOLS 实测值），0.48 元/天
    #   · 固定 21 个 → 0.40 元/天，但会砍掉鑫鑫点名保留的几项
    # 为什么敢给这么多：原来平均也是 19 个，26 个只多 7 个；但"每轮选哪 19 个"
    # 在变，工具块一变，排在 messages 之前的那一整段连同后面几十 k 历史全部按未命中
    # 重算。多带 7 个工具的代价（约 2,000 字符）远小于一次重建（约 0.02 元）。
    # 名单 = 7 天内 **≥2 次真实调用** 的 21 个 + 鑫鑫明确要求保留的 5 个。
    # ---- 真在用（日志「使用工具：」统计）----
    "send_message_to_user",
    "send_group_msg",           # 2026-11-21 她自己能去群里说话
    "remember_person",           # 2026-11-21 介绍人时她自己记
    "recall_transcript",
    "shihai_recall",
    "post_douyin",              # 用户在等的那一步，见下方原注释
    "query_schedule",           # 同上
    "reply_douyin_comment",
    "read_douyin_comments",
    "submit_douyin_code",
    "check_likes",
    "cover_song_by_name",
    "cover_audio",
    "send_voice",
    "dafeiyu_sing",
    "dafeiyu_draw",
    "send_sticker",
    "add_sticker",
    "write_diary",
    "read_diary",
    "remember_commitment",
    "create_future_task",
    "web_search_bocha",
    # ---- 鑫鑫 2026-11-20 点名保留：发空间/动态、改签名、读对方资料、RVC 翻唱调参 ----
    "qq_post_feed",
    "qq_ai_post_feed",
    "qq_set_signature",
    "get_user_info",
    "tune_cover_params",
    # ---- 已下架，保留位置说明（补 key 后加回即可）----
    # uapi_misc_weather：api_key 一直是空串，调用必 401，花的是"常驻税"换 401。
    # get_weather_meme：天气入口，schema 仅 169 字符，留作兜底。
    "get_weather_meme",
    "memory_remember",
)

# 踩坑案例 #20261120-01（顺序不稳定）：原来这里直接是 frozenset(...)。
# frozenset 的迭代顺序由字符串 hash 决定，而 Python 默认开启 hash 随机化，
# 于是**每次重启后常驻工具的排列都可能变**。tools 段排在 messages 之前，
# 顺序一变就是另一串字节，重启后第一笔请求必然全 miss —— 先把顺序钉死，
# 再谈命中率。RESIDENT_TOOLS 保留 frozenset 只用于成员判断（O(1)）。
RESIDENT_ORDER_TOOLS = RESIDENT_ORDER
RESIDENT_TOOLS = frozenset(RESIDENT_ORDER)

# 「延续上一轮那件事」的短指令。这类消息本身没有语义信息，向量检索必然把它
# 召回到 send_voice / send_message_to_user 之类的高频工具，而把上一轮真正
# 在等确认的那个工具挤出去。
# 2026-11-16 11:30 实测：用户对「要不要发抖音」回了单个「发」，工作集整体
# 切换（top-1 未覆盖），post_douyin 丢失 → 她拿不到工具，改发了一条语音，
# 「已清空文字，只发语音」「消息为空，跳过发送阶段」，抖音一条没发出去，
# 用户等验证码等了个空。
# 处理：命中此表且存在上一轮工作集时原样沿用，不做重建 —— 语义上「发」
# 指的就是上一轮那件事，沿用上一轮比任何检索都准，且前缀不变、缓存照打。
_CONT_RE = re.compile(
    r"^(发|发吧|发出去|发一下|发呀|发了|发布|发这个|发这条|好|好的|好呀|行|可以|"
    r"来吧|来|做|做吧|去吧|开始|嗯|确认|就这个|就它|按吧|点吧|继续|走|要)"
    r"[。！？，,.!?~～ \u3000]*$"
)

# 上线红线：涉及底层代码执行 / 文件操作 / 设备控制的工具，禁止进入动态检索池。
# 现在运行时 71 个工具里一个都没有（已核过清单），这里是给未来插件留的硬闸：
# 一旦新装的插件带来这类能力，select() 会强制把它们并进 keep，并打一行 warning。
HIGH_RISK_PATTERNS = (
    "shell", "bash", "python", "exec_code", "run_code", "eval",
    "terminal", "subprocess", "cmd_run", "computer_use", "sandbox",
    "file_write", "write_file", "read_file", "filesystem", "file_system",
    "remove_file", "delete_file", "install_plugin", "uninstall_plugin",
)


def is_high_risk(name: str) -> bool:
    low = str(name or "").lower()
    return any(p in low for p in HIGH_RISK_PATTERNS)


def _cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0 or nb == 0:
        return 0.0
    return dot / (na * nb)


def _lexical_score(query: str, text: str) -> float:
    """词面命中：字符 bigram Jaccard，兜底语义没覆盖的情况。0-1。"""
    def grams(s: str) -> set[str]:
        s = "".join(ch for ch in s if not ch.isspace())
        if len(s) <= 1:
            return {s} if s else set()
        return {s[i:i + 2] for i in range(len(s) - 1)}

    gq, gt = grams(query), grams(text)
    if not gq or not gt:
        return 0.0
    inter = len(gq & gt)
    return inter / len(gq | gt)


class ToolRetriever:
    """工具语义索引 + 每轮动态检索。索引按工具名集合缓存，工具增减时自动重建。"""

    def __init__(self, cache_path: str, api_base: str, api_key: str,
                 top_k: int = 10, alpha: float = 0.75):
        self.cache_path = cache_path
        self.api_base = api_base.rstrip("/")
        self.api_key = api_key
        self.top_k = top_k
        self.alpha = alpha
        # name -> {"text": 用于检索的描述文本, "vec": 向量}
        self._index: dict[str, dict[str, Any]] = {}
        self._loaded = False
        # sid -> 上一轮的 keep 列表（会话级粘滞，见 _sticky_merge）
        self._sticky: dict[str, list[str]] = {}
        # sid -> 连续保持了几轮（只放内存：重启后重新计也无所谓）
        self._sticky_age: dict[str, int] = {}
        # sid -> 上一次做检索用的 query（用于识别"同一句用户消息的续轮"）
        self._last_query: dict[str, str] = {}
        self._sticky_loaded = False

    # ---------- 缓存 ----------

    def _load_cache(self) -> None:
        if self._loaded:
            return
        try:
            with open(self.cache_path, "r", encoding="utf-8") as f:
                self._index = json.load(f)
        except FileNotFoundError:
            self._index = {}
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"[toolrag] 索引缓存读取失败，重建: {exc}")
            self._index = {}
        self._loaded = True

    def _save_cache(self) -> None:
        try:
            os.makedirs(os.path.dirname(self.cache_path), exist_ok=True)
            with open(self.cache_path, "w", encoding="utf-8") as f:
                json.dump(self._index, f, ensure_ascii=False)
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"[toolrag] 索引缓存写入失败: {exc}")

    # ---------- 工作集落盘 ----------
    #
    # 为什么必须落盘（2026-11-16 实测）：
    #   粘滞集原本只在内存里，进程一重启就空了。重启只要 20 秒，DeepSeek 服务端
    #   的前缀缓存（TTL 5 分钟以上）其实还活着；真正让缓存失效的不是重启本身，
    #   而是重启后客户端重新检索出**另一套工具集**——tools schema 排在 messages
    #   之前，差一个工具名，后面整段历史前缀就全部作废，按全价重算。
    #   把工作集写到磁盘，重启后原样读回来，工具列表字节不变，前缀继续命中。
    #   今天 12 个 boot 编号、命中率掉到 30.3%（前一天 48.3%），大头就在这里。
    #
    # 为什么用 os.replace：写到 .tmp 再原子替换，避免进程在写一半时被杀掉，
    # 留下一个半截 JSON 让下次启动去解析。

    # 注意：STICKY_KEEP 与上面的 STICKY_MAX 是两个不同的上限，别混。
    #   STICKY_MAX（模块级，20）= **单个会话**的工作集能有多大 → 直接决定单轮
    #                             tool schema 的字符数与 token；
    #   STICKY_KEEP（本类属性，40）= 磁盘上**保留多少个会话**的工作集 → 只决定
    #                             文件长度，与单轮 token 无关。
    # 前置假设：单进程运行；工具索引变更后必须重启才能让工作集校验生效。
    # （多实例同时写同一个 .sticky.json 时，os.replace 的原子性只在单进程内成立。）
    STICKY_KEEP = 40

    def _sticky_path(self) -> str:
        return self.cache_path + ".sticky.json"

    def _load_sticky(self) -> None:
        if self._sticky_loaded:
            return
        self._sticky_loaded = True
        try:
            with open(self._sticky_path(), "r", encoding="utf-8") as f:
                data = json.load(f)
        except FileNotFoundError:
            return
        except Exception as exc:  # noqa: BLE001 - 文件坏了就当没有，不阻断主链路
            logger.warning(f"[toolrag-sticky] 工作集恢复失败，按空处理: {exc}")
            return
        if not isinstance(data, dict):
            return
        for k, v in data.items():
            if isinstance(v, list) and v:
                self._sticky[str(k)] = [str(n) for n in v]
        # 语义校验：语法合法不等于语义合法。工具被删、插件被关之后，工作集里
        # 会留着已经不在注册表里的名字，读回来就是一组死引用——模型拿着它调
        # 一个不存在的工具，比空工作集更糟（会直接报错再白烧一轮）。
        # 索引为空时不校验（首次启动索引还没建，此时清空会把正常数据误杀）。
        if self._index:
            for sid, names in list(self._sticky.items()):
                alive = [n for n in names
                         if n in self._index or n in RESIDENT_TOOLS]
                gone = [n for n in names if n not in alive]
                if not gone:
                    continue
                logger.warning("[toolrag-sticky] 工具已删除，从工作集移除: %s (sid=%s)",
                               ",".join(gone), sid[:12])
                if alive:
                    self._sticky[sid] = alive
                else:
                    self._sticky.pop(sid, None)
        if self._sticky:
            logger.info("[toolrag-sticky] 从磁盘恢复 %d 个会话的工作集（重启后前缀可续）",
                        len(self._sticky))

    def _save_sticky(self) -> None:
        try:
            path = self._sticky_path()
            os.makedirs(os.path.dirname(path), exist_ok=True)
            # dict 保持插入顺序：超出上限时丢最早写入的会话
            if len(self._sticky) > self.STICKY_KEEP:
                for stale in list(self._sticky)[: len(self._sticky) - self.STICKY_KEEP]:
                    self._sticky.pop(stale, None)
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self._sticky, f, ensure_ascii=False)
            os.replace(tmp, path)
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"[toolrag-sticky] 工作集写盘失败: {exc}")

    # ---------- embedding ----------

    async def _embed(self, texts: list[str]) -> list[list[float]]:
        headers = {"Authorization": f"Bearer {self.api_key}",
                   "Content-Type": "application/json"}
        payload = {"model": EMBED_MODEL, "input": texts if len(texts) > 1 else texts[0]}
        timeout = aiohttp.ClientTimeout(total=60)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.post(self.api_base + "/embeddings",
                                    headers=headers, json=payload) as resp:
                if resp.status != 200:
                    body = await resp.text()
                    raise RuntimeError(f"embedding {resp.status}: {body[:150]}")
                data = await resp.json()
        items = sorted(data["data"], key=lambda d: d["index"])
        return [d["embedding"] for d in items]

    # ---------- 建索引 ----------

    @staticmethod
    def _tool_text(tool: Any) -> str:
        name = str(getattr(tool, "name", "") or "")
        desc = str(getattr(tool, "description", "") or "")
        return f"{name}。{desc}".strip()

    async def sync_index(self, tools: Iterable[Any]) -> None:
        """与运行时工具集对齐：新增的算向量，消失的移除。名字集合不变则跳过。"""
        self._load_cache()
        tools = list(tools)
        live_names = {str(getattr(t, "name", "")) for t in tools}
        cached_names = set(self._index.keys())
        # 移除已注销工具
        for gone in cached_names - live_names:
            self._index.pop(gone, None)
        new_tools = [t for t in tools
                     if str(getattr(t, "name", "")) not in cached_names]
        if not new_tools and live_names == cached_names:
            return
        if new_tools:
            texts = [self._tool_text(t) for t in new_tools]
            # 分批，避免单次 body 过大（百炼批量上限 10）
            B = 10
            vecs: list[list[float]] = []
            for i in range(0, len(texts), B):
                vecs.extend(await self._embed(texts[i:i + B]))
            for t, text, vec in zip(new_tools, texts, vecs):
                self._index[str(getattr(t, "name", ""))] = {"text": text, "vec": vec}
        self._save_cache()
        logger.info(f"[toolrag] 索引就绪：{len(self._index)} 个工具（本次新增 {len(new_tools)}）")

    # ---------- 检索 ----------

    async def select(self, query: str, sid: str = "") -> tuple[list[str], list[tuple[str, float]]]:
        """返回 (应保留的工具名, 全部打分明细)。明细用于 shadow 诊断。

        sid 非空时走**会话级粘滞**：本次 keep 与上一轮 keep 求并集，只增不减，
        且已有成员顺序保持不变、新成员追加在尾部。原因见 _sticky_merge。
        """
        self._load_cache()
        self._load_sticky()
        if not self._index:
            return list(RESIDENT_ORDER), []
        q = str(query or "").strip()
        if not q:
            # 纯图片/语音：只给常驻，不做语义检索
            return self._with_high_risk(list(RESIDENT_ORDER)), []
        # 延续性短指令（「发」「好」「可以」）：沿用上一轮工作集。
        # 见常量 _CONT_RE 顶部说明——这类消息检索不出上一轮在等确认的工具。
        _prev = self._sticky.get(sid) if sid else None
        if _prev and _CONT_RE.match(q):
            logger.info("[toolrag-sticky] sid=%s 延续指令「%s」→ 沿用上一轮 %d 个工具",
                        sid[:12], q, len(_prev))
            return list(_prev), []
        # 续轮短路（2026-11-20）：tool loop 里每追加一次工具结果就要再请求一次模型，
        # 而每次都用 event.message_str 当 query —— **同一句用户消息**。原来的流程
        # 会为这几次续轮各跑一次 embedding + 全量打分，得出的 keep 与上一轮逐字相同，
        # 纯属重复计算：钱花在 embedding 上，时间花在一次同步 HTTP 上。
        # 这里直接比对 query：一模一样就直接复用上一轮 keep，一个字节都不动，
        # 前缀不变 → 续轮必然命中缓存。（用户真重复发同一句话时复用也无害，
        # 那正好就是她上一轮在用的集合。）
        if sid and q and self._last_query.get(sid) == q and _prev:
            logger.info("[toolrag-sticky] sid=%s 续轮复用（同一句 query，跳过检索）%d 个工具",
                        sid[:12], len(_prev))
            return list(_prev), []
        qvec = (await self._embed([q]))[0]
        scored: list[tuple[str, float]] = []
        for name, item in self._index.items():
            sem = _cosine(qvec, item["vec"])
            lex = _lexical_score(q, item["text"])
            score = self.alpha * sem + (1 - self.alpha) * lex
            scored.append((name, score))
        scored.sort(key=lambda x: -x[1])
        picked = [name for name, _ in scored[: self.top_k]]
        # 同族共同召回：命一族任一成员就把整族给模型（实测任务族/搜索族靠单条
        # top-k 会互斥挤压，见 modules/tool_families.py 顶部说明）
        keep = list(dict.fromkeys(list(RESIDENT_ORDER) + families.expand(picked)))
        # 硬预算：常驻 6 在前、检索 top-k 次之、族展开在尾部，超出 20 先砍尾部的
        # 低置信族成员，等价于"族展开最多补 4 个"。高危工具在截断之后强行并入，
        # 宁可超一两个也不放开红线。
        if len(keep) > MAX_TOOLSET:
            keep = keep[:MAX_TOOLSET]
        keep = self._with_high_risk(keep)
        # 踩坑案例 #20261120-02：所有出口先钉常驻，见 _pin_resident。
        keep = self._pin_resident(keep)
        if sid:
            keep = self._sticky_merge(sid, keep, picked,
                                      top_score=(scored[0][1] if scored else 0.0))
            # 记下这句 query：下一次请求若还是同一句，就是续轮，直接复用。
            self._last_query[sid] = q
        return keep, scored

    def _pin_resident(self, names: list[str], sid: str = "") -> list[str]:
        """把常驻集按固定顺序钉在头部，其余成员保持原相对顺序。

        踩坑案例 #20261120-02（常驻被旧粘滞集挡住）：`.sticky.json` 里存的是上一代
        策略留下的工作集，`_sticky_merge` 只要发现本轮 top-1 落在旧集里就原样复用，
        于是新扩的常驻工具一个都进不来。2026-11-20 首次重启实测：下发 20 个全是旧
        动态集，qq_post_feed / write_diary / web_search_bocha 等 19 个常驻工具全缺，
        「固定集」实际没生效，跨轮命中只从 21.3% 抬到 43.6%。
        钉法：常驻按 RESIDENT_ORDER 排在前，旧会话里真在用的非常驻工具保持原相对
        顺序跟在后面；超出 STICKY_MAX 只砍尾部，绝不动常驻。
        """
        rest = [n for n in names if n not in RESIDENT_TOOLS]
        merged = list(RESIDENT_ORDER) + rest
        if len(merged) > STICKY_MAX:
            merged = merged[:STICKY_MAX]
        if list(names) == merged:
            return merged
        dropped = max(0, len(RESIDENT_ORDER) + len(rest) - STICKY_MAX)
        logger.info("[toolrag-sticky] %s常驻钉入 %d→%d 个（补 %d%s）",
                    f"sid={sid[:12]} " if sid else "", len(names), len(merged),
                    len([n for n in RESIDENT_ORDER if n not in names]),
                    f"，截尾 {dropped}" if dropped else "")
        if sid:
            self._sticky[sid] = merged
            self._sticky_age[sid] = 0
            self._save_sticky()
        return merged

    def _sticky_merge(self, sid: str, keep: list[str], picked: list[str],
                      top_score: float = 0.0) -> list[str]:
        """会话级粘滞工具集（钉住工作集，只在高置信换话题时才整体换）。

        实测依据（scripts/token_budget/measure_toolset_churn.py）：
          相邻两轮的动态集 Jaccard 只有 0.49，完全稳定仅 6.7%。
          而 tools schema 排在 messages 之前——工具集一变，后面的整段历史前缀
          缓存全部作废；历史均值 18k token 全价重算，远比省下的 2.5k 字符贵。
          省 schema 却把缓存打碎，是负收益。

        为什么不是「只增不减的并集」：
          实测并集每轮加 4~14 个（同族展开本身很大），5 轮就撑到 50 个，
          必然频繁整组重建——那正是要避免的抖动。

        因此改成「钉住工作集」：
          · 上一轮的集合仍覆盖本轮 top-1 命中 → **原样复用，一个字节都不变**，
            前缀完全不动，缓存必然命中；
          · 覆盖不足（真换了话题/换了族）→ 整体换成本轮 keep，接受这一次重建。
        效果：稳定轮次占多数，重建只在话题迁移时发生（离线对照见脚本）。
        单轮上限 STICKY_MAX 兜底，防止某轮同族展开过大。
        """
        prev = self._sticky.get(sid)
        if prev:
            prev = self._pin_resident(prev, sid)
        # 只看**最相关的那个**（top-1）。用 top-3 判定过严：top-3 里常混着低分的
        # 填充项，几乎每轮都不满足 → 每轮都切换，等于没做粘滞（实测 17:02 那批）。
        if prev and len(prev) <= STICKY_MAX and picked and picked[0] in prev:
            # 话题还在原集合里：清零冷却计数，继续原样复用。
            self._sticky_age[sid] = 0
            return prev
        age = self._sticky_age.get(sid, 0)
        # 冷却期内不换，除非新话题的置信度足够高。
        # 为什么要冷却：keep 一变，排在 messages 之前的工具块整段作废，
        # 后面几十 k 历史全部按未命中重算——换一次的钱远超省下的几百字符。
        # 2026-11-20 实测 486 轮里 243 轮在换（50%），跨轮命中只有 21%。
        if prev and len(prev) <= STICKY_MAX and age < MIN_HOLD_ROUNDS and top_score < SWITCH_MIN_SCORE:
            self._sticky_age[sid] = age + 1
            logger.info("[toolrag-sticky] sid=%s 冷却沿用 %d/%d（top-1 未覆盖，"
                        "top_score=%.2f < %.2f）集合 %d 个",
                        sid[:12], age + 1, MIN_HOLD_ROUNDS, top_score,
                        SWITCH_MIN_SCORE, len(prev))
            return prev
        if prev:
            # 尾部追加优先（见 STICKY_APPEND 顶部说明）：prev 的顺序一个不动，
            # 新成员只加在末尾，前缀里前面那一大段仍逐字相同 → 缓存继续命中。
            _add = [n for n in keep if n not in prev][:STICKY_APPEND]
            if _add and len(prev) + len(_add) <= STICKY_MAX:
                merged = list(prev) + _add
                self._sticky[sid] = merged
                self._sticky_age[sid] = 0
                self._save_sticky()
                logger.info("[toolrag-sticky] sid=%s 尾部追加 %d 个（%s）→ %d 个，前缀不变",
                            sid[:12], len(_add), ",".join(_add), len(merged))
                return merged
            logger.info("[toolrag-sticky] sid=%s 工作集切换 %d→%d（top_score=%.2f, "
                        "冷却 %d 轮已满或高置信）",
                        sid[:12], len(prev), len(keep), top_score, age)
        self._sticky[sid] = list(keep)
        self._sticky_age[sid] = 0
        self._save_sticky()
        return keep

    def _with_high_risk(self, keep: list[str]) -> list[str]:
        """红线兜底：把本轮注册表里的高危工具强制并进 keep（不进检索池）。"""
        high = [n for n in self._index.keys() if is_high_risk(n)]
        if not high:
            return keep
        merged = list(dict.fromkeys(list(keep) + high))
        logger.warning("[toolrag] 高危工具强制常驻（禁止动态裁剪）=%s", ",".join(high))
        return merged
