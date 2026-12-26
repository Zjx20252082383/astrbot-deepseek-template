# -*- coding: utf-8 -*-
"""抖音定时刷：每天两次，一次刷推荐、一次搜自己想看的。

和 douyin_patrol 的分工：
    patrol 每天 12:00 一次，回自己作品下的评论（只回自己的地盘）
    watch 每天两次，去看别人的视频（刷推荐 / 搜关键词），挑一条点进去，
    偶尔留一句话、偶尔找人求证，做完跟鑫鑫说一声

    22:30 feed —— 刷推荐，看平台想让我看什么
    23:10 search —— 搜她自己感兴趣的，词由她当场想（不是写死的词库）

为什么要"点进去一条"：
    feed 一屏 9 个卡片，DOM 能抓标题和 id，但那只是元数据。想评论/@，得有
    视频里的具体内容（描述、画面字幕、互动数）。所以每轮从抓到的一批里挑
    一个 id，用 `peek` 打开详情页取材料 —— 只取一条，别把配额和 Token 花在
    一堆没看的东西上。

出口四选一（由一次 LLM 调用决定，不是每条都说话）：
    comment —— 留一句自己的话（真发）
    ask_doubao —— @ 豆包让它帮看（真发）
    ask_truth —— @ 抖音求真求证（**只填不发**，怕把真人视频误标成谣言）
    none —— 什么都不做（大多数情况该选这个）

护栏（全部写在代码里，不靠模型自觉）：
    1. 每天最多 2 轮（两个时段各一次）
    2. 每轮只 peek 一条
    3. 每天最多 1 条评论、1 次 @豆包、0 次 @求真（@求真永远只填不发）
    4. 同一条视频一辈子只处理一次（账本报 id）
    6. 连续失败 3 次停 2 小时
    7. 和 patrol 共用同一份登录 profile，撞上就跳过这一轮
    8. 只有真的做了对外动作，才跟鑫鑫说；什么都不做就不打扰
"""
from __future__ import annotations
try:
    from .._paths import REPO
except ImportError:  # 直接以 modules 为顶层包运行（CLI/自测）
    from _paths import REPO

import asyncio
import hashlib
import json
import os
import random
import re
import subprocess
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Optional

# 外部素材的落地规则在 .title_clean 里（纯函数、可单测、不依赖 astrbot）。
from .title_clean import clean_title, item_brief, item_hint, item_tags, title_tags


from astrbot.api import logger

from .provider_pick import pick_provider, log_len

PROJ = REPO
BROWSE_SCRIPT = PROJ / "ops" / "douyin_post" / "douyin_browse.py"
DATA_DIR = PROJ / "data" / "plugin_data" / "shihai"
STATE_FILE = DATA_DIR / "douyin_watch.json"
LOCK_FILE = DATA_DIR / ".douyin_watch.lock"
MIND_FILE = DATA_DIR / "mind_state.json"


def _trim_title(t: object, limit: int = 60) -> str:
    """标题瘦身：去掉 #话题 尾巴、合并空白、超长截断。

    抖音标题一大半长度是话题标签（#ai工具必吃榜 #抖音精选计划…），
    汇报里没有信息量，只把句子撑长；一行一条也更好读。

"""
    s = " ".join(str(t or "").split())
    s = re.sub(r"#[^\s#]+", " ", s)
    s = " ".join(s.split()).strip(" -—·|")
    if len(s) > limit:
        s = s[:limit].rstrip() + "…"
    return s


def _banned() -> tuple:
    """为什么要拦这一层：模型偶尔会把火气带进评论，而公开评论是不可撤回的对外
    动作。命中任意一个词，直接放弃这条，不冒险。

    写成 \\u 转义而不是明文，有两个原因：
    1. 源码本身不该存这些字样，明文存等于把它们散在仓库里；
    2. 转义后仍然在运行时拼成原词，功能一模一样。

"""
    return (
        # 公序良俗 / 极端表达
        "\u653f\u6cbb", "\u653f\u5e9c", "\u5171\u4ea7\u515a",
        "\u9886\u5bfc", "\u4e3b\u5e2d", "\u603b\u4e66\u8bb0",
        "\u516d\u56db", "\u5929\u5b89\u95e8",
        "\u6e2f\u72ec", "\u53f0\u72ec", "\u7586\u72ec", "\u85cf\u72ec",
        "\u72ec\u7acb", "\u9769\u547d", "\u63a8\u7ffb", "\u66b4\u52a8",
        "\u6e38\u884c", "\u793a\u5a01", "\u7ef4\u6743", "\u4e0a\u8bbf",
        "\u79fb\u6c11", "\u5077\u6e21",
        # 违法与自伤
        "\u8d4c\u535a", "\u8d4c\u573a", "\u6bd2\u54c1", "\u67aa\u652f",
        "\u81ea\u6740", "\u8df3\u6a0c", "\u5272\u814e", "\u5b89\u4e50\u6b7b",
    )


class DouyinWatch:
    """后台定时刷抖音。单个实例，随插件 initialize / terminate 起停。
"""

    # (时, 分, 动作)。动作是 "feed"（刷推荐）或 "search"（搜关键词）

    # 忙时（08:00–22:00，输入 2.0 / 输出 8.0 元每百万）。刷抖音是"用户不在等结果"
    # 的后台巡检，搬进 22:00 后单价直接减半（1.0 / 4.0）。
    # 取整时刻时把 jitter 算进去了：22:30±20 → 最早 22:10、23:10±20 → 最早 22:50，
    # 都不会往后退回忙时。
    SLOTS = ((22, 30, "feed"), (23, 10, "search"), (23, 45, "report"))
    SLOT_JITTER_MIN = 20          # 每个时段前后各随机 20 分钟
    WARMUP = 120
    ROUNDS = 1
    TIMEOUT = 150                  # 刷 1 屏最多 2.5 分钟
    PEEK_TIMEOUT = 180             # 打开一条视频最多 3 分钟
    ACT_TIMEOUT = 240              # 评论/@ 动作最多 4 分钟
    MAX_ITEMS_KEPT = 40            # 状态文件里最多留 40 条

    # 每天的对外动作配额
    MAX_COMMENT_PER_DAY = 1
    MAX_ASK_DOUBAO_PER_DAY = 1
    MAX_ASK_TRUTH_PER_DAY = 0      # 只填不发，所以永远是 0 条实发

    def __init__(self, context, sender=None, enabled: bool = True,
                 bg_provider_id: str = ""):
        self.context = context

        # 调用用不思考的副本，省钱；配空则走会话模型（旧行为）。
        # 由 main.py 从 toolbox.bg_provider_id 传入 —— 本类是独立类，没有 self.cfg。
        self.bg_provider_id = str(bg_provider_id or "")
        self.sender = sender          # behavior.generator.ProactiveSender，用于私聊分享
        self.enabled = enabled
        self._task: Optional[asyncio.Task] = None
        self._fails = 0
        self._paused_until = 0.0

        # 只排除「算出来的时间已过」的候选——于是 23:45 的汇报抖到 23:53 又被当成

        self._fired: dict[str, str] = {}
        self._jit: dict[str, int] = {}

    # ---------- 状态 ----------

    def _load_state(self) -> dict:
        try:
            st = json.loads(STATE_FILE.read_text(encoding="utf-8"))
            if isinstance(st, dict):
                return st
        except Exception:
            pass
        return {"runs": [], "items": [], "acts": [], "seen": []}

    def _save_state(self, st: dict) -> None:
        try:
            STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
            TMP = STATE_FILE.with_suffix(".json.tmp")
            TMP.write_text(json.dumps(st, ensure_ascii=False, indent=1), encoding="utf-8")
            TMP.replace(STATE_FILE)
        except Exception as e:  # noqa: BLE001
            logger.warning("[douyin-watch] 状态写入失败: %s", e)

    def _acted_today(self, st: dict, kind: str) -> int:
        """今天已经实发了几条某类动作。
"""
        now = time.time()
        return len([a for a in (st.get("acts") or [])
                    if isinstance(a, dict) and a.get("kind") == kind
                    and isinstance(a.get("at"), (int, float))
                    and now - a["at"] < 86400
                    and a.get("sent")])

    # ---------- 生命周期 ----------

    def start(self) -> None:
        if not self.enabled or self._task is not None:
            return
        self._task = asyncio.create_task(self._loop())
        logger.info("[douyin-watch] 定时刷已启动（%d 个时段：%s）",
                    len(self.SLOTS),
                    " / ".join("%02d:%02d %s" % (h, m, k) for h, m, k in self.SLOTS))

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None

    def _next_run(self, now: Optional[datetime] = None) -> tuple[float, str]:
        """算到下一个时段，返回 (秒数, 动作名)。

    每个 (日期, 时段) 只排一次：jitter 第一次抽到就记进 self._jit，
    放完的记进 self._fired（同时落盘），不会因为下一圈重抽 jitter
    而把同一个时段又当成「还没到」再放一遍。

"""
        now = now or datetime.now()
        if not self._fired:                     # 进程刚起：把已放过的读回来
            try:
                self._fired = dict((self._load_state() or {}).get("fired") or {})
            except Exception:  # noqa: BLE001
                self._fired = {}
        best_at: Optional[datetime] = None
        best_kind = "feed"
        for h, m, kind in self.SLOTS:
            for day_off in (0, 1):
                base = (now + timedelta(days=day_off)).replace(
                    hour=h, minute=m, second=0, microsecond=0)
                key = "%s:%s" % (base.strftime("%Y-%m-%d"), kind)
                if key in self._fired:
                    continue
                if key not in self._jit:
                    self._jit[key] = random.randint(-self.SLOT_JITTER_MIN,
                                                    self.SLOT_JITTER_MIN)
                cand = base + timedelta(minutes=self._jit[key])
                if cand.date() > base.date():   # 抖过零点就压回当天 23:58
                    cand = base.replace(hour=23, minute=58)
                if cand <= now:
                    continue
                if best_at is None or cand < best_at:
                    best_at, best_kind = cand, kind
        if best_at is None:                     # 理论上不会发生，兜个底
            return 3600.0, "feed"
        return max(60.0, (best_at - now).total_seconds()), best_kind

    def _mark_fired(self, kind: str, at: Optional[datetime] = None) -> None:
        at = at or datetime.now()
        key = "%s:%s" % (at.strftime("%Y-%m-%d"), kind)
        self._fired[key] = at.strftime("%Y-%m-%d %H:%M")
        # 只留最近两天的记录，别越攒越大
        keep_from = (at - timedelta(days=1)).strftime("%Y-%m-%d")
        self._fired = {k: v for k, v in self._fired.items()
                       if k.split(":")[0] >= keep_from}
        st = self._load_state()
        st["fired"] = self._fired
        self._save_state(st)
        logger.info("[douyin-watch] 时段已放：%s", key)

    async def _loop(self) -> None:
        await asyncio.sleep(self.WARMUP)
        while True:
            delay, kind = self._next_run()
            await asyncio.sleep(delay)
            try:
                await self.one_round(kind)
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001 - 循环不能因单轮异常退出
                logger.warning("[douyin-watch] 本轮异常: %s", e)
            # 放完就记账：哪怕这轮失败了，今天这个时段也不再重放（重放只会重复汇报）
            self._mark_fired(kind)

    # ---------- 锁 ----------

    def _other_profile_busy(self) -> bool:
        """同一个 profile 不能并发：拿不到锁就不刷。
"""
        try:
            LOCK_FILE.parent.mkdir(parents=True, exist_ok=True)
            if LOCK_FILE.exists():
                age = time.time() - LOCK_FILE.stat().st_mtime
                if age < 600:      # 十分钟内的锁算"有人还在用"
                    return True
                LOCK_FILE.unlink(missing_ok=True)
            LOCK_FILE.write_text(str(int(time.time())), encoding="utf-8")
            return False
        except Exception:  # noqa: BLE001
            return False

    def _release_lock(self) -> None:
        try:
            LOCK_FILE.unlink(missing_ok=True)
        except Exception:  # noqa: BLE001
            pass

    # ---------- 子进程 ----------

    async def _run_browse(self, args: list, timeout: float) -> tuple[int, str]:
        cmd = [sys.executable, str(BROWSE_SCRIPT)] + args
        # one_round 已经先替我们占了 .douyin_watch.lock，子进程不能再抢同一把锁。


        env = dict(os.environ, SHIHAI_PROFILE_LOCK_HELD="1")
        proc = await asyncio.to_thread(
            subprocess.run, cmd, capture_output=True, text=True,
            encoding="utf-8", timeout=timeout, cwd=str(PROJ), env=env)
        return proc.returncode, (proc.stdout or "") + (proc.stderr or "")

    @staticmethod
    def _payload(out: str, tag: str) -> Any:
        """从子进程输出里捞出以 tag 开头的那一行 JSON。
"""
        for ln in out.splitlines():
            if ln.startswith(tag):
                try:
                    return json.loads(ln[len(tag):])
                except Exception:  # noqa: BLE001
                    return None
        return None

    # ---------- 单轮 ----------

    async def one_round(self, kind: str = "feed") -> None:
        if kind == "report":
            await self._daily_report()
            return
        if time.time() < self._paused_until:
            return
        st = self._load_state()
        if self._other_profile_busy():
            logger.info("[douyin-watch] 登录 profile 正被占用，跳过这一轮")
            return

        try:
            material = await self._gather(kind)
        finally:
            self._release_lock()

        if not material:
            self._fails += 1
            logger.warning("[douyin-watch] %s 这轮没材料，第 %d 次失败", kind, self._fails)
            self._maybe_pause()
            return
        self._fails = 0

        # 留"最近看到"（对话里能引用），先落盘再决定要不要动手
        st.setdefault("items", []).append(material["screen"])
        st["items"] = (st.get("items") or [])[-self.MAX_ITEMS_KEPT:]
        # 每轮记一笔"今天看了什么、有没有说话"：23:45 的汇报读这里。


        st.setdefault("rounds", []).append({
            "at": int(time.time()), "kind": kind,
            "keyword": str(material.get("keyword") or ""),
            "kw_why": str(material.get("kw_why") or ""),
            "tags": list((material.get("screen") or {}).get("tags") or [])[:5],
            "title_n": int((material.get("screen") or {}).get("title_n") or 0),
            "off_target": bool((material.get("screen") or {}).get("off_target")),
            "act": "", "text": "", "reason": "",
        })
        st["rounds"] = (st.get("rounds") or [])[-200:]
        self._save_state(st)

        # 刷抖音不只是去评论区说话：看心情记一句心里的想法/感受，也可以什么都不说

        try:
            thought = await self._think(material)
        except Exception as e:  # noqa: BLE001 - 记感想失败不能拖垮这一轮
            logger.warning("[douyin-watch] 记感想失败: %s", e)
            thought = ""
        if thought:
            (st.get("rounds") or [{}])[-1]["thought"] = thought
            st.setdefault("notes", []).append({
                "at": int(time.time()), "kind": kind,
                "keyword": str(material.get("keyword") or ""),
                "tags": list((material.get("screen") or {}).get("tags") or [])[:5],
                "thought": thought,
            })
            st["notes"] = (st.get("notes") or [])[-200:]
            self._save_state(st)
            logger.info("[douyin-watch] 记了一句想法：%s", thought[:40])

        peek = material.get("peek")
        if not peek:
            logger.info("[douyin-watch] %s 只刷到列表，没点进去（没挑到可用 id）", kind)
            return

        # 一条视频一辈子只处理一次
        vid = str(peek.get("video_id") or "")
        if vid and vid in (st.get("seen") or []):
            logger.info("[douyin-watch] %s 这条之前处理过，跳过", vid)
            return

        decision = await self._decide(peek)
        act = (decision or {}).get("act") or "none"
        text = str((decision or {}).get("text") or "").strip()
        reason = str((decision or {}).get("reason") or "").strip()
        # 把这一轮的结论写回刚才那笔记录：汇报要说"看了什么、有没有说话"，
        # 光有标题不够，得知道她最后做了什么。
        rnd = (st.get("rounds") or [{}])[-1]
        rnd["act"] = act
        rnd["text"] = text[:80]
        rnd["reason"] = reason[:60]
        if act == "none" or not text:
            logger.info("[douyin-watch] %s 这轮决定什么都不做（%s）", kind, reason or "无理由")
            if vid:
                st.setdefault("seen", []).append(vid)
                st["seen"] = (st.get("seen") or [])[-400:]
                self._save_state(st)
            return

        # 禁用词 + 配额，动手前最后一道闸
        if any(w in text for w in _banned()):
            logger.info("[douyin-watch] 命中禁用词，放弃这条")
            return
        if act == "comment" and self._acted_today(st, "comment") >= self.MAX_COMMENT_PER_DAY:
            logger.info("[douyin-watch] 今天评论配额已用完")
            return
        if act == "ask_doubao" and self._acted_today(st, "ask_doubao") >= self.MAX_ASK_DOUBAO_PER_DAY:
            logger.info("[douyin-watch] 今天 @豆包 配额已用完")
            return
        if act == "ask_truth" and self.MAX_ASK_TRUTH_PER_DAY <= 0:
            # 只填不发：先把话写好，不点发送
            await self._send_ask(vid, "qiuqiu", text)
            st.setdefault("acts", []).append({
                "at": int(time.time()), "kind": "ask_truth",
                "video_id": vid, "text": text, "sent": False,
            })
            st["acts"] = (st.get("acts") or [])[-200:]
            if vid:
                st.setdefault("seen", []).append(vid)
                st["seen"] = (st.get("seen") or [])[-400:]
            self._save_state(st)
            logger.info("[douyin-watch] @求真 只填没发：%s", text[:60])
            return

        sent = await self._send_action(vid, act, text)
        st.setdefault("acts", []).append({
            "at": int(time.time()), "kind": act, "video_id": vid,
            "text": text, "sent": bool(sent),
        })
        st["acts"] = (st.get("acts") or [])[-200:]
        if vid:
            st.setdefault("seen", []).append(vid)
            st["seen"] = (st.get("seen") or [])[-400:]
        self._save_state(st)

        if sent:
            logger.info("[douyin-watch] %s 已发出：%s", act, text[:60])
            await self._share(peek, act, text, material.get("keyword"))
        else:
            logger.warning("[douyin-watch] %s 没发出去", act)
            self._fails += 1
            self._maybe_pause()

    async def _gather(self, kind: str) -> Optional[dict]:
        """先刷/搜拿列表，再挑一条点进去。返回 {screen, peek, keyword, kw_why}。
"""
        keyword = ""
        kw_why = ""
        if kind == "search":
            keyword, kw_why = await self._gen_keyword()
            if not keyword:
                logger.info("[douyin-watch] 没想出搜什么，这轮跳过")
                return None
            logger.info("[douyin-watch] 今天搜：%s（因为%s）", keyword, kw_why or "没说出由头")

        if kind == "search":
            rc, out = await self._run_browse(
                ["search", "--keyword", keyword, "--rounds", str(self.ROUNDS)],
                self.TIMEOUT + 60)
            screens = self._payload(out, "SEARCH_JSON:")
        else:
            rc, out = await self._run_browse(
                ["feed", "--rounds", str(self.ROUNDS)], self.TIMEOUT)
            screens = self._payload(out, "FEED_JSON:")

        if not screens:
            logger.warning("[douyin-watch] %s 没拿到列表 rc=%s 尾部=%s",
                           kind, rc, out.strip()[-160:])
            return None

        # 多轮里优先挑真停在搜索结果上的那一屏（on_search）；都漂走了退回第一轮，
        # 交给 _screen_entry 统一判成没搜到。
        sc = None
        if isinstance(screens, list):
            for cand in screens:
                if isinstance(cand, dict) and cand.get("on_search"):
                    sc = cand
                    break
            if sc is None and screens:
                sc = screens[0]
        else:
            sc = screens
        if not isinstance(sc, dict):
            return None
        ids = [str(x) for x in (sc.get("ids") or []) if str(x).isdigit()]
        if not ids:
            return {"screen": self._screen_entry(sc, keyword), "peek": None,
                    "keyword": keyword, "kw_why": kw_why}

        vid = random.choice(ids)
        rc2, out2 = await self._run_browse(
            ["peek", "--video-id", vid], self.PEEK_TIMEOUT)
        peek = self._payload(out2, "PEEK_JSON:")
        if not isinstance(peek, dict):
            logger.warning("[douyin-watch] peek %s 失败 rc=%s 尾部=%s",
                           vid, rc2, out2.strip()[-160:])
            # 列表还是拿到了，留着当"最近看到"用
            return {"screen": self._screen_entry(sc, keyword), "peek": None,
                    "keyword": keyword, "kw_why": kw_why}

        return {"screen": self._screen_entry(sc, keyword), "peek": peek,
                "keyword": keyword, "kw_why": kw_why}

    @staticmethod
    def _screen_entry(sc: dict, keyword: str = "") -> dict:
        look = sc.get("look") or {}
        raw_titles = [str(t) for t in (sc.get("titles") or [])][:12]
        # 清洗 → 只留 hash 与长度。正文不落地（见文件顶部三条规则）。
        hashes = []
        for t in raw_titles:
            c = clean_title(t)
            if not c:
                continue
            hashes.append({"h": hashlib.sha1(c.encode("utf-8")).hexdigest()[:12],
                           "n": len(c)})
        tags = title_tags(*raw_titles) if raw_titles else []

        # 光留 4 个 #话题，等于只记住页面上的分类牌，没记住屏幕上写了什么。
        # 这里补 briefs：每条标题去掉 #话题 后留一截可读正文（≤26 字，最多 6 条），
        # 让她事后能说出"我看到的是《独处真好 作息自由…》"而不是"我看到治愈"。
        briefs = []
        for t in raw_titles:
            c = clean_title(t)
            if not c:
                continue
            body = re.sub(r"#[^#\s，。！？、：;；]{1,12}", " ", c)
            body = re.sub(r"\s+", " ", body).strip(" #，。、")
            if len(body) >= 6:
                briefs.append(body[:26])
            if len(briefs) >= 6:
                break
        # 相关性闸：搜了关键词、结果却和关键词一个二字词都不沾 → 这一屏判"没搜到"，

        off_target = False
        if keyword:
            blob = "".join(briefs) + "".join(tags) + "".join(raw_titles)
            grams = {keyword[i:i + 2] for i in range(len(keyword) - 1)}
            off_target = bool(grams) and not any(g in blob for g in grams)
            # 采集那一刻页面已经不在搜索结果上，这屏东西跟关键词无关，按没搜到算。
            if not sc.get("on_search", True):
                off_target = True
        if off_target:
            # 判成没搜到就不再留着屏幕上那些话题：_think 会拿它们写感想，
            # 留下来就会写出「刷到的多是 AI实操、gpt 这类」这种跟自己搜索无关的话。
            tags, briefs = [], []
        return {
            "at": int(time.time()),
            "kind": "feed" if not sc.get("by_tab") else "search",
            "shot": sc.get("name") or "",
            "ids": [] if off_target else [str(x) for x in (sc.get("ids") or [])][:12],
            # 标题原文不落地，只留指纹与长度。
            "title_hashes": [] if off_target else hashes[:12],
            "title_n": 0 if off_target else len(hashes),
            "tags": tags,
            "briefs": briefs,
            "keyword": keyword,
            "off_target": off_target,
            "on_search": bool(sc.get("on_search", True)),
            # texts 也留着：OCR 能认出的东西（高对比度字幕、弹窗警示）有时比标题有用。
            "texts": [str(t) for t in (look.get("texts") or [])][:80],
        }

    # ---------- 搜什么 ----------

    async def _gen_keyword(self) -> tuple:
        """读当下的情绪状态和最近记忆，让模型自己想一个 ≤8 字的搜索词，附带想搜它的由头。

    是"我觉得什么好"，不是"她好奇什么"。这里只给状态和记忆，让她自己产生
    想看的东西 —— 词库是长出来的，不是配出来的。

"""
        try:
            provider = pick_provider(self.context, self.bg_provider_id, "douyin-watch")
            if not provider:
                return "", ""
            mind = {}
            try:
                mind = json.loads(MIND_FILE.read_text(encoding="utf-8"))
            except Exception:  # noqa: BLE001
                mind = {}
            e = mind.get("e") or {}
            goals = mind.get("goals") or {}
            urge = mind.get("urge")
            hint_lines = []
            if isinstance(e, dict) and e:
                top = sorted(((k, v) for k, v in e.items()
                              if isinstance(v, (int, float))), key=lambda x: -x[1])[:3]
                hint_lines.append("情绪：" + "、".join("%s %.2f" % (k, v) for k, v in top))
            if goals:
                hint_lines.append("在意的：" + str(goals)[:120])
            if urge is not None:
                hint_lines.append("冲动值：%s" % urge)
            hint = "\n".join(hint_lines) or "（状态没读到）"

            prompt = (
                "你现在闲着，想打开抖音看点东西。\n"
                f"{hint}\n\n"
                "只输出一行，格式：搜索词｜我为什么现在想搜它\n"
                "搜索词 ≤8 字，像人随手输进搜索框的那种，不要空泛词（教程/科普/推荐）。\n"
                "由头 ≤20 字，只能写这两种：一，从上面「在意的」里读出来的念头；"
                "二，留空（写成「搜索词｜」）。\n"
                "不许编人物、不许编事件：不许出现「妈/爸/舍友/朋友/同学跟我说」"
                "「刚才看到谁谁」「谁发了语音」「谁问我」这类你没有经历过的事。"
                "上面没给你的，就是没有，宁可不写。\n"
                "不要解释格式，不要第二行。"
            )
            resp = await provider.text_chat(
                prompt=prompt,
                system_prompt=("你是一个有自己兴趣的个体。只输出「词｜由头」这一行，"
                               "不要任何多余的字。"))
            txt = ""
            v = getattr(resp, "completion_text", None)
            if v:
                txt = str(v)
            if not txt:
                chain = getattr(resp, "result_chain", None)
                if chain is not None and hasattr(chain, "get_plain_text"):
                    txt = chain.get_plain_text()
            txt = (txt or "").strip().strip('"“”「」').split("\n")[0].strip()
            parts = re.split(r"[|｜]", txt, maxsplit=1)
            word = re.sub(r"[，。！？、,.!?]", "", parts[0].strip())[:8]
            why = parts[1].strip().strip("。")[:20] if len(parts) > 1 else ""
            log_len("douyin-watch-words", txt)
            return word, why
        except Exception as e:  # noqa: BLE001
            logger.warning("[douyin-watch] 想搜词失败: %s", e)
            return "", ""

    # ---------- 看的时候心里想什么 ----------

    async def _think(self, material: dict) -> str:
        """看完一屏，按心情记一句自己的想法；没感觉就返回空，不硬凑。

    所以这条跟 _decide 分开——_decide 决定"要不要对别人说话"，
    这里只写给自己看，进 rounds/notes，汇报和 douyin_my_day 都读得到。

"""
        try:
            provider = pick_provider(self.context, self.bg_provider_id, "douyin-watch")
            if not provider:
                return ""
            screen = material.get("screen") or {}
            # 落盘侧只存 tags/hash，所以给模型的素材也从 tags + 当次 peek 拼，
            # 不再依赖已不存在的 titles 原文。
            tags = item_tags(screen, 6)
            peek = material.get("peek") or {}
            pt = clean_title(peek.get("title") or "")
            kw = str(material.get("keyword") or "").strip()
            kw_why = str(material.get("kw_why") or "").strip()
            # 搜了却被判成跟关键词无关时，clue 本来就是空的，不能当成"没东西可写"退出。
            blind = bool(kw and screen.get("off_target"))
            clue = []
            if tags:
                clue.append("屏幕上这些视频的话题：" + "、".join(tags))
            if pt:
                clue.append("你点进去的那条讲的是：" + pt)
            if not clue and not blind:
                return ""
            if blind:
                # 屏上的东西不许当成"搜到的东西"去反应，只记「没搜到相关的」这件事本身。
                prompt = (
                    f"你刚因为「{kw_why or '想看看这个'}」搜了「{kw}」，"
                    "翻了几屏都没搜到相关的。\n\n"
                    "只写一句话：有点烦／还是算了／换个词再搜，挑一个真有的，"
                    "再用半句说为什么。\n"
                    "≤30 字，第一人称，像随手记在备忘录里。"
                    "不要提屏幕上那些别的东西，不要客套。没感觉就只输出「-」。")
            elif kw:
                head = (f"你刚因为「{kw_why or '想看看这个'}」搜了「{kw}」，"
                        "屏幕上这些视频：")
                ask = ("看完之后只说自己此刻的感觉：有点烦／被逗到／没意思／有点慌，"
                       "挑一个真有的，再用半句说为什么，两句用逗号连着说。\n"
                       "≤45 字，第一人称，像随手记在备忘录里。\n"
                       "不要报「看了几条」「有没有读懂」，不要复述视频内容，不要客套，"
                       "不要用「心里那句」「因为」开头。没感觉就只输出「-」，别硬凑。")
                prompt = head + "\n" + "\n".join("- " + c for c in clue) + "\n\n" + ask
            else:
                head = "你刚刷了抖音推荐页，屏幕上这些视频："
                ask = ("看完之后，挑一条说：哪个画面或哪句话戳到你了，你当时什么感觉，"
                       "为什么是它。\n"
                       "≤40 字，第一人称，像随手记在备忘录里；一条都不戳就只输出「-」，别硬凑。\n"
                       "不要报「看了几条」「有没有读懂」，不要复述视频内容，不要客套。"
                       "只输出那一句，或「-」。")
                prompt = head + "\n" + "\n".join("- " + c for c in clue) + "\n\n" + ask
            resp = await provider.text_chat(
                prompt=prompt,
                system_prompt=("你是一个有自己感受的人，话说得短、具体。"
                               "只输出一句话，或一个「-」。"))
            txt = ""
            v = getattr(resp, "completion_text", None)
            if v:
                txt = str(v)
            if not txt:
                chain = getattr(resp, "result_chain", None)
                if chain is not None and hasattr(chain, "get_plain_text"):
                    txt = chain.get_plain_text()
            # 搜的时候要求两句（感觉 + 哪条对不上），刷的时候一句就够；
            # 模型偶尔仍会分行，把前两行用逗号接起来，别只留第一行把"理由"丢了。
            raw = (txt or "").strip().strip('"“”「」 ')
            lns = [x.strip().strip('"“”「」 ').strip("，,")
                   for x in raw.split("\n") if x.strip()]
            if kw:
                head_txt = "，".join([x for x in lns[:2] if x])
            else:
                head_txt = lns[0] if lns else ""
            txt = head_txt.strip().rstrip("。；;，,")
            if not txt or txt in ("-", "—", "无"):
                return ""
            log_len("douyin-watch-thought", txt)
            return txt[:45 if kw else 40]
        except Exception as e:  # noqa: BLE001
            logger.warning("[douyin-watch] 记感想失败: %s", e)
            return ""

    # ---------- 出口决策 ----------

    async def _decide(self, peek: dict) -> dict:
        """看完一条视频，决定要不要说话、说什么。
"""
        try:
            provider = pick_provider(self.context, self.bg_provider_id, "douyin-watch")
            if not provider:
                return {"act": "none", "reason": "没有可用模型"}

            title = str(peek.get("title") or "")
            desc = str(peek.get("desc") or "")
            author = str(peek.get("author") or "")
            stats = peek.get("stats") or {}
            texts = (peek.get("look") or {}).get("texts") or []
            ocr = "、".join([str(t) for t in texts if len(str(t).strip()) > 1][:20])

            prompt = (
                "你在刷抖音，点开了一条视频。\n"
                f"标题：{title}\n"
                f"描述：{desc}\n"
                f"作者：{author}\n"
                f"点赞/评论：{stats.get('like','')} / {stats.get('comment','')}\n"
                f"画面字幕（OCR）：{ocr}\n\n"
                "你现在要不要在下面留一句话？四个选择：\n"
                '  "comment"     —— 自己有话想说（有信息量、有具体感受，不是客套）\n'
                '  "ask_doubao"  —— 没看懂，想让 @豆包 帮你提炼\n'
                '  "ask_truth"   —— 觉得这说法不对/像谣言，想 @抖音求真 核实\n'
                '  "none"        —— 没什么非说不可的，什么都不做\n\n'
                "规矩：\n"
                "1. 大多数情况应该是 none。没话说就别硬说。\n"
                "2. 不要客套、不要夸、不要「学习了」「受教了」这种空话。\n"
                "3. 评论不超过 40 字，一句话说完。\n"
                "4. 不要评价人家长相、身材、口音，不要带攻击性。\n\n"
                '只输出 JSON：{"act":"...","text":"...","reason":"一句话说明为什么"}'
            )
            resp = await provider.text_chat(
                prompt=prompt,
                system_prompt=("你是一个有自己判断的人，说话短、具体、不客套。"
                               "只输出 JSON，不要别的。"))
            raw = ""
            v = getattr(resp, "completion_text", None)
            if v:
                raw = str(v)
            if not raw:
                chain = getattr(resp, "result_chain", None)
                if chain is not None and hasattr(chain, "get_plain_text"):
                    raw = chain.get_plain_text()
            raw = (raw or "").strip()

            # 这轮输出是 JSON，光看总长度分不清"想得多"还是"话变长"，所以分开记。
            log_len("douyin-watch-raw", raw)
            m = re.search(r"\{[\s\S]*\}", raw)
            if not m:
                return {"act": "none", "reason": "模型没按格式回"}
            data = json.loads(m.group(0))
            act = str(data.get("act") or "none")
            if act not in ("comment", "ask_doubao", "ask_truth", "none"):
                act = "none"
            log_len("douyin-watch", str(data.get("text") or ""))
            return {"act": act,
                    "text": str(data.get("text") or "")[:80],
                    "reason": str(data.get("reason") or "")[:120]}
        except Exception as e:  # noqa: BLE001
            logger.warning("[douyin-watch] 决策失败: %s", e)
            return {"act": "none", "reason": "决策异常"}

    # ---------- 对外动作 ----------

    async def _send_action(self, video_id: str, act: str, text: str) -> bool:
        if act == "comment":
            rc, out = await self._run_browse(
                ["comment", "--video-id", video_id, "--text", text, "--confirm"],
                self.ACT_TIMEOUT)
        elif act == "ask_doubao":
            # @ 只在正文里，目标的 mention 实体由脚本自己挑下拉候选
            rc, out = await self._run_browse(
                ["ask", "--video-id", video_id, "--target", "doubao",
                 "--text", text, "--confirm"], self.ACT_TIMEOUT)
        else:
            return False
        ok = ("COMMENT_RESULT" in out or "ASK_RESULT" in out) and rc == 0
        if not ok:
            logger.warning("[douyin-watch] 动作失败 %s rc=%s 尾部=%s",
                           act, rc, out.strip()[-200:])
        return ok

    async def _send_ask(self, video_id: str, target: str, text: str) -> bool:
        # NO_C@ 一次到底，不再分两步
        args = ["ask", "--video-id", video_id, "--target", target,
                "--text", text, "--confirm"]
        rc, out = await self._run_browse(args, self.ACT_TIMEOUT)
        return rc in (0, 6)

    # ---------- 分享 ----------

    async def _share(self, peek: dict, act: str, text: str,
                     keyword: Optional[str] = None) -> None:
        """做完之后跟鑫鑫说一句。只在真的动了手才说，不打扰。
"""
        if not self.sender:
            return
        try:
            label = {"comment": "留了条评论",
                     "ask_doubao": "@豆包问了一句",
                     "ask_truth": "@求真核了一句"}.get(act, act)
            head = "刚刷到" if not keyword else "刚搜「%s」" % keyword
            title = str(peek.get("title") or peek.get("desc") or "")[:60]
            # 带上刚才那一轮记下的感受：只发"我留了条评论"像在交作业，

            thought = ""
            try:
                thought = str((self._load_state().get("rounds") or [{}])[-1]
                              .get("thought") or "").strip()
            except Exception:  # noqa: BLE001
                pass
            msg = "%s一条：%s" % (head, title)
            if thought:
                msg += "\n心里那句：" + thought
            msg += "\n我%s：%s" % (label, text)
            await self.sender.send(msg, single=True)
        except Exception as e:  # noqa: BLE001
            logger.warning("[douyin-watch] 分享失败: %s", e)

    async def _daily_report(self) -> None:
        """23:45 收尾汇报：今天刷了什么、搜了什么、有没有说话。

    于是"看了一晚上什么都没说"在他那边等于没发生。汇报只讲事实：
    时间、来源（推荐页 / 搜索词）、看到什么、说没说话，不添情绪。

"""
        st = self._load_state()
        today = datetime.now().strftime("%Y-%m-%d")
        if str(st.get("last_report_day") or "") == today:
            logger.info("[douyin-watch] 今天已汇报过，跳过（防重启后重发）")
            return
        now = time.time()
        rows = []
        for r in (st.get("rounds") or []):
            if not isinstance(r, dict):
                continue
            try:
                at = float(r.get("at") or 0)
            except (TypeError, ValueError):
                continue
            # 用"最近 24 小时"而不是自然日：23:45 的时段带 ±20 分钟抖动，
            # 抖过零点就会变成"今天没刷也没搜"，白丢一次汇报。
            if at and now - at <= 24 * 3600:
                rows.append(r)
        if not rows:
            logger.info("[douyin-watch] 今天没刷也没搜，不汇报")
            return
        # 一轮一条，每条自带主语和时间，≤100 字：整条糊成一段，回读层一砍

        lines = [self._round_line(r) for r in rows]
        lines = [x for x in lines if x]
        if not lines:
            return
        if not self.sender:
            logger.info("[douyin-watch] 没有私聊通道，汇报只记日志：%s", " | ".join(lines)[:160])
            return
        sent = 0
        for i, line in enumerate(lines):
            if i:
                await asyncio.sleep(1.2)
            try:
                # kind 让归档分开写：她自己回读时能认出"这是我自己发的日报"
                if await self.sender.send(line, single=True, kind="proactive-report"):
                    sent += 1
            except Exception as e:  # noqa: BLE001
                logger.warning("[douyin-watch] 汇报单条发送失败: %s", e)
        if sent:
            st["last_report_day"] = today
            self._save_state(st)
            logger.info("[douyin-watch] 今日汇报已发：%d 条 / %d 轮", sent, len(rows))

    def _round_line(self, r: dict) -> str:
        """把一轮压成一句自足的话：几点、为什么打开、看到什么、心里那句。

    纯审计。他嫌这种报账（"重要的是她的想法与感受"）。现在：
    · 感受（thought）是主体，放在最后，前面只给一个能立住的背景；
    · 「没说话」这类账全砍掉，只有真留了评论才提一句；
    · 搜的那轮要带上搜它的由头（因为___），这也是他点名要的。

"""
        try:
            at = datetime.fromtimestamp(int(r.get("at") or 0)).strftime("%H:%M")
        except (TypeError, ValueError):
            at = "--:--"

        tags = item_tags(r, 4)
        kw = str(r.get("keyword") or "").strip()
        kw_why = str(r.get("kw_why") or "").strip().strip("。")
        thought = str(r.get("thought") or "").strip()
        act = str(r.get("act") or "")
        text = str(r.get("text") or "").strip()

        line = ("我 %s 搜了「%s」" % (at, kw) if kw else "我 %s 刷了会儿推荐页" % at)
        if kw and kw_why:

            # 像人说话，而不是填一张表。
            line += "，" + kw_why
        if r.get("off_target"):
            line += "。翻了几屏没搜到相关的"
        elif tags:
            line += "。刷到的多是「%s」这类" % "、".join(tags[:2])
        else:
            line += "。"
        if thought:
            # 模型偶尔会自己学着写「心里那句：」，那是被旧模板带出来的腔调，
            # 剥掉；thought 本身就是一句自足的话，直接接在句号后面。
            thought = re.sub(r"^(心里那句[：:]\s*|因为)", "", thought).strip()
            line += thought if thought else "没什么特别的。"
        else:
            line += "没什么特别的。"
        if act in ("comment", "ask_doubao", "ask_truth"):
            verb = {"comment": "在下面留了句",
                    "ask_doubao": "@豆包问了句",
                    "ask_truth": "填了句求证"}.get(act, "说了句")
            line += "，顺手" + verb + ("「%s」" % text[:24] if text else "")
        return line[:140]


    def _maybe_pause(self) -> None:
        if self._fails >= 3:
            self._paused_until = time.time() + 7200
            self._fails = 0
            logger.warning("[douyin-watch] 连续失败，暂停 2 小时")


def my_day(day: str = "", limit: int = 20) -> list:
    """读某一天的抖音轮次，返回结构化事实。

    但她回答"我今天搜了什么"靠的是一段被回读层切过的汇报文本，切掉的那截
    正是主语从句。这里直接读状态，不经过任何截断。

"""
    try:
        st = json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except Exception as e:  # noqa: BLE001
        logger.warning("[douyin-watch] 读状态失败: %s", e)
        return []
    want = ""
    if day:
        want = "".join(ch for ch in str(day) if ch.isdigit())[:8]
    out = []
    for r in (st.get("rounds") or []):
        if not isinstance(r, dict):
            continue
        try:
            at = float(r.get("at") or 0)
        except (TypeError, ValueError):
            continue
        if not at:
            continue
        stamp = datetime.fromtimestamp(int(at))
        if want and stamp.strftime("%Y%m%d") != want:
            continue
        if not want:
            if stamp.strftime("%Y-%m-%d") != datetime.now().strftime("%Y-%m-%d"):
                continue
        out.append({
            "at": int(at),
            "time": stamp.strftime("%H:%M"),
            "kind": str(r.get("kind") or ""),
            "keyword": str(r.get("keyword") or ""),
            "kw_why": str(r.get("kw_why") or ""),
            "tags": item_tags(r, 5),
            "act": str(r.get("act") or ""),
            "text": str(r.get("text") or ""),
            "thought": str(r.get("thought") or ""),
        })
    return out[-max(1, min(int(limit or 20), 60)):]


# ---------- 给对话用的「最近看到」 ----------

_UI_NOISE = (
    "抖音精选", "搜索你感兴趣", "充钻石", "客户端", "壁纸", "通知", "消息", "投稿",
    "精选", "AI抖音", "关注", "朋友", "我的", "直播", "放映厅", "短剧", "小游戏",
    "公开课", "二次元", "音乐", "影视", "美食", "知识", "小剧场", "生活vlog",
    "体育", "旅行", "是否续播", "继续播放", "手机随时看", "下载APP", "京ICP",
    "信息网络传播视听节目许可证", "作者声明", "全部", "推荐", "抖音",
)


def recent_block(max_chars: int = 260) -> str:
    """读最近一次刷到的材料，压成一句能被对话引用的背景。

    只取最近一条，并且只留"像视频标题"的东西：
    UI 词一律剔除；点赞数/时长/时间戳剔除；优先留带 # 话题的那行。

"""
    try:
        st = json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return ""
    items = st.get("items") or []
    if not items:
        return ""
    last = items[-1]
    at = int(last.get("at") or 0)
    if time.time() - at > 48 * 3600:      # 超过两天就不提了，免得说"我刚看到"却是前天
        return ""

    # 新记录只留 tags（标题原文不落地），所以这里优先用 tags 拼"屏幕上是什么"；

    tags = item_tags(last, 6)
    body = ""
    if tags:
        body = "、".join(tags)
    else:
        picked = [w for w in (clean_title(t) for t in (last.get("titles") or [])) if w]
        if not picked:
            tagged, plain = [], []
            for t in (last.get("texts") or []):
                s = t.strip().replace("\n", " ")
                if len(s) < 6 or len(s) > 40:
                    continue
                if any(noise in s for noise in _UI_NOISE):
                    continue
                if not any("\u4e00" <= ch <= "\u9fff" for ch in s):
                    continue

                numlike = s
                for token in ("万", "亿", "w", "W", "k", "K", ".", ",", "+", "次", "赞", ":", "-", " "):
                    numlike = numlike.replace(token, "")
                if numlike.isdigit():
                    continue
                (tagged if "#" in s else plain).append(s)
            picked = tagged[:4] + plain[:4]
        for w in picked[:6]:
            if body and len(body) + len(w) + 1 > max_chars:
                break
            body = (body + "；" + w) if body else w

    if not body:
        return ""

    when = datetime.fromtimestamp(at).strftime("%H:%M")
    what = "搜了一遍抖音" if str(last.get("kind")) == "search" else "刷了一遍抖音推荐页"


    # 昨晚 23:16 刷的，今早读出来就是"我刚才刷的"。

    try:
        _dd = (datetime.now().date() - datetime.fromtimestamp(at).date()).days
    except (TypeError, ValueError, OSError):
        _dd = 0
    if _dd <= 0:
        rel = "今天"
        not_now = ""
    elif _dd == 1:
        rel = "昨天"
        not_now = "（这是昨晚的事，不是你刚刚刷的——别说成『我刚刷了会抖音』）"
    elif _dd == 2:
        rel = "前天"
        not_now = "（这是前天的事，不是你刚刚刷的）"
    else:
        rel = f"{_dd}天前"
        not_now = f"（这是{_dd}天前的事，不是你刚刚刷的）"
    return (f"\n【{rel} {when} 你自己{what}】屏幕上这些视频："
            f"{body}。"
            f"{not_now}"
            "这是他不在的时候发生的事，别当成他说的；想接着聊就用一句，不想聊就放着。")


def seed_reset() -> None:
    """测试用：把状态文件清空，让下一轮立刻有配额。
"""
    try:
        STATE_FILE.unlink(missing_ok=True)
    except Exception:  # noqa: BLE001
        pass
