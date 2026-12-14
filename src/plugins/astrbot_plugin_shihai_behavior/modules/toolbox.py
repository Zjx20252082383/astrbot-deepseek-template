"""AstrBot 插件：QQ 资料与空间工具箱（大肥鱼版）

双通道设计：
1. LLM 工具通道（主路径）：把改昵称、改签名、发说说、点赞/评论/回复/删除说说、名片赞做成
   function calling 工具，由模型用大白话触发，返回的是「人格化提示语」而不是
   固定模板，因此对话里没有人机感。
2. 斜杠指令通道（兜底）：/改头像 /改昵称 /改签名 /名片赞 /发说说 /说说列表
   /赞说说 /评说说 /回复评论 /删说说，方便手动操作。

空间接口部分参考了 Zhalslar/astrbot_plugin_qzone 的实现：
- Cookie 上下文缓存（uin / skey / p_skey），按 TTL 自动刷新
- 登录态失效（401 / -3000）自动重登并重试
- 非标准 JSON / JSONP 响应解析
- 发说说支持附图（cgi_upload_image + pic_bo/richval）

依赖支持扩展 API 的 OneBot v11 实现（aiocqhttp 适配器）。
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import random
import re
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, AsyncGenerator
from urllib.parse import unquote, urlparse

import aiohttp

from astrbot import logger
from astrbot.api.event import AstrMessageEvent, filter
from astrbot.api.message_components import At, Image

from .base import SuiteBase, resolve_data_dir, to_int
from .tool_retriever import ToolRetriever
from . import ctx_sanitize

# 沿用旧插件的数据目录名，历史说说与操作记录可以直接继承
NAME = "astrbot_plugin_qq_toolbox"

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/138.0.0.0 Safari/537.36"
)

BASE_URL = "https://user.qzone.qq.com"

# 空间接口（与参考插件保持一致）
API_UPLOAD = "https://up.qzone.qq.com/cgi-bin/upload/cgi_upload_image"
API_PUBLISH = (
    "https://user.qzone.qq.com/proxy/domain/taotao.qzone.qq.com/cgi-bin/emotion_cgi_publish_v6"
)
API_DELETE = (
    "https://h5.qzone.qq.com/proxy/domain/taotao.qzone.qq.com/cgi-bin/emotion_cgi_delete_v6"
)
API_COMMENT = (
    "https://user.qzone.qq.com/proxy/domain/taotao.qzone.qq.com/cgi-bin/emotion_cgi_re_feeds"
)
API_REPLY = (
    "https://user.qzone.qq.com/proxy/domain/taotao.qzone.qq.com/cgi-bin/emotion_cgi_re_feeds"
)
API_LIST = (
    "https://user.qzone.qq.com/proxy/domain/taotao.qq.com/cgi-bin/emotion_cgi_msglist_v6"
)
API_LIKE = (
    "https://user.qzone.qq.com/proxy/domain/w.qzone.qq.com/cgi-bin/likes/internal_dolike_app"
)

# 登录态失效的错误码
CODE_LOGIN_EXPIRED = -3000
CODE_IMAGE_EXPIRED = -100

# 鑫鑫话里出现这些词，就提醒她这次可以顺手改个签名
MOODS = {
    "在夸你": ["真棒", "真厉害", "好厉害", "你厉害", "太强了", "好聪明", "真聪明", "真乖", "好可爱", "真可爱", "最喜欢你", "夸你"],
    "在说你，你有点委屈": ["好笨", "真笨", "笨死", "笨蛋", "讨厌你", "烦死", "没用", "闭嘴", "滚", "傻", "凶你", "不理你"],
    "说今天是他的生日": ["我生日", "我的生日", "生日快乐", "过生日"],
}

DEFAULT_POST_PROMPT = (
    "写一条你此刻的 QQ 空间说说，用你自己的口吻，40 字以内，可以带一点情绪、吐槽或感慨。"
)


class _SelfBotEvent:
    """主动发说说时的最小 event 替身。

    _post_feed -> _get_session -> _call 链路只用到
    event.bot / event.get_self_id() / event.unified_msg_origin 三样东西，
    这里用鸭子类型补齐，避免为定时任务伪造完整 AstrMessageEvent。
    """

    unified_msg_origin = ""

    def __init__(self, bot: Any, self_id: str = ""):
        self.bot = bot
        self._self_id = str(self_id or getattr(bot, "self_id", "") or "")

    def get_self_id(self) -> str:
        return self._self_id

HELP_TEXT = """QQ 工具箱指令（也可以直接用大白话跟她说，不必用指令）：
/改头像（消息附图片）  修改机器人头像
/改昵称 <昵称>  修改机器人 QQ 昵称
/改签名 <内容>  修改机器人个性签名
/名片赞 [@某人] [次数]  给名片点赞
/发说说 <内容>（可附图）  发布空间说说
/ai说说 [主题]  让她用模型自己写一条说说（也可用 /写说说）
/说说列表 [数量]  查看最近说说（带序号和评论序号）
/赞说说 [序号]  给说说点赞
/评说说 [序号] <内容>  评论说说
/回复评论 <说说序号> <评论序号> <内容>  回复某条评论
/删说说 [序号]  删除说说"""


def hash33(seed: str) -> int:
    """QQ 空间 g_tk 计算。"""
    value = 5381
    for char in seed:
        value += (value << 5) + ord(char)
    return value & 0x7FFFFFFF


def parse_cookies(raw: Any) -> dict[str, str]:
    """把字符串 / 列表 / 字典形态的 Cookie 统一成字典。"""
    jar: dict[str, str] = {}
    if not raw:
        return jar
    if isinstance(raw, dict):
        return {str(k): str(v) for k, v in raw.items()}
    if isinstance(raw, list):
        for item in raw:
            if isinstance(item, dict) and item.get("name") is not None:
                jar[str(item["name"])] = str(item.get("value", ""))
        return jar
    if isinstance(raw, str):
        for part in raw.split(";"):
            part = part.strip()
            if not part:
                continue
            if "=" in part:
                key, _, val = part.partition("=")
                jar[key.strip()] = val.strip()
            else:
                jar[part] = ""
    return jar


def extract_cookies(resp: Any) -> str:
    """从 get_cookies / get_credentials 的返回中取出 Cookie 字符串。"""
    if not isinstance(resp, dict):
        return ""
    data = resp.get("data", resp)
    if isinstance(data, str):
        return data.strip()
    if isinstance(data, dict):
        for key in ("cookies", "cookie"):
            val = data.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()
            if isinstance(val, list):
                parts = [
                    f"{item.get('name')}={item.get('value', '')}"
                    for item in val
                    if isinstance(item, dict) and item.get("name") is not None
                ]
                if parts:
                    return "; ".join(parts)
    return ""


def parse_json(text: str) -> dict:
    """解析 JSONP / 非标准 JSON 响应。"""
    text = (text or "").strip()
    if not text:
        raise RuntimeError("空间接口返回内容为空")
    if "data error" in text[:200].lower():
        raise RuntimeError("空间接口返回 data error：登录态或 g_tk 可能失效")
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise RuntimeError(f"空间接口返回内容异常：{text[:120]}")
    payload = text[start:end + 1].replace("undefined", "null")
    try:
        data = json.loads(payload)
    except json.JSONDecodeError:
        try:
            import json5  # type: ignore

            data = json5.loads(payload)
        except Exception as exc:
            snippet = re.sub(r"\s+", " ", text)[:160]
            raise RuntimeError(f"空间接口返回的不是 JSON：{snippet}") from exc
    if not isinstance(data, dict):
        raise RuntimeError("空间接口返回的不是对象")
    return data


def split_sources(raw: str) -> list[str]:
    """把逗号/空格/换行分隔的图片地址拆开。"""
    return [item for item in re.split(r"[\s,，;]+", raw or "") if item]


def clean_text(value: Any, limit: int = 80) -> str:
    """去掉空间正文里的 HTML / 表情标记，压成一行。"""
    text = re.sub(r"<[^>]+>", "", str(value or ""))
    text = re.sub(r"\[em\].*?\[/em\]", "", text)
    text = re.sub(r"\{.*?\}", "", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit] + "…" if len(text) > limit else text


@dataclass
class QZoneSession:
    """一次空间请求所需的登录上下文。"""

    uin: str
    skey: str = ""
    p_skey: str = ""
    csrf_token: str = ""

    @property
    def g_tk(self) -> str:
        seed = self.p_skey or self.skey
        if seed:
            return str(hash33(seed))
        if self.csrf_token.isdigit():
            return self.csrf_token
        return "0"

    def cookies(self) -> dict[str, str]:
        return {
            "uin": f"o{self.uin}",
            "skey": self.skey,
            "p_skey": self.p_skey,
        }

    def headers(self, url: str) -> dict[str, str]:
        host = urlparse(url).hostname or "user.qzone.qq.com"
        return {
            "User-Agent": UA,
            "Referer": f"{BASE_URL}/{self.uin}",
            "Origin": BASE_URL,
            "Host": host,
            "Connection": "keep-alive",
        }


class ToolboxMixin(SuiteBase):
    # 写操作频控：每日上限（配置键, 默认值, 中文名）
    LIMITS = {
        "like": ("daily_like_limit", 20, "说说点赞"),
        "comment": ("daily_comment_limit", 10, "说说评论/回复"),
        "delete": ("daily_delete_limit", 5, "删除说说"),
        "card_like": ("daily_card_like_limit", 30, "名片赞"),
    }

    def setup_toolbox(self) -> None:
        # uin -> 最近一次说说列表
        self._toolbox_last_list: dict[str, list[dict]] = {}
        # 主动心情动态：缓存最近一次 aiocqhttp 连接，供定时任务在无会话时发说说
        self._toolbox_bot_ref: Any = None
        self._toolbox_self_id: str = ""
        self._toolbox_auto_task: asyncio.Task | None = None
        # self_id -> (会话, 刷新时间)
        self._toolbox_sess_cache: dict[str, tuple[QZoneSession, float]] = {}
        self._toolbox_sess_locks: dict[str, asyncio.Lock] = {}
        self._toolbox_http: aiohttp.ClientSession | None = None
        # 上一次写操作时间，用于全局冷却
        self._toolbox_last_write = 0.0
        # sender_id -> (最近一张图的来源, 记录时间)，支持「先发图再说换头像」
        self._recent_images: dict[str, tuple[str, float]] = {}
        # 动态工具检索器（懒加载）；None 表示尚未初始化
        self._tool_retriever: ToolRetriever | None = None
        try:
            self._toolbox_history_path = os.path.join(
                self.module_data_dir(NAME), "history.json"
            )
        except Exception as exc:
            logger.warning(f"[qq_toolbox] 获取数据目录失败，改用当前目录: {exc}")
            self._toolbox_history_path = os.path.join(
                os.path.dirname(os.path.abspath(__file__)), "history.json"
            )

    def _toolbox_cfg(self, key, default=None):
        return self.cfg("toolbox", key, default)

    def _search_intent(self, query: str) -> bool:
        """这一句是不是在要求查资料。空 query 一律算否。"""
        try:
            return bool(self._SEARCH_INTENT.search(str(query or "")))
        except Exception:  # noqa: BLE001
            return False

    def _emit_probe(self, req, ts, tools, now_chars: int) -> None:
        """打一条 [cache-probe]，并给每个新 sysh 落一份 system 全文。

        两条路径共用；只读，只在变化时写盘。
        """
        try:
            import hashlib as _hl
            _sys_now = str(getattr(req, "system_prompt", "") or "")
            _tj = json.dumps(
                [{"n": getattr(t, "name", ""),
                  "d": str(getattr(t, "description", "") or ""),
                  "p": getattr(t, "parameters", {}) or {}}
                 for t in getattr(ts, "tools", [])],
                ensure_ascii=False, sort_keys=True, default=str)
            _cx = getattr(req, "contexts", None) or []
            _cx_head = json.dumps(_cx[:3], ensure_ascii=False,
                                  sort_keys=True, default=str)
            _sysh = _hl.md5(_sys_now.encode()).hexdigest()[:10]
            logger.info("[cache-probe] sysh=%s syslen=%d toolsh=%s tooln=%d "
                        "ctxheadh=%s ctxn=%d schema=%d",
                        _sysh, len(_sys_now),
                        _hl.md5(_tj.encode()).hexdigest()[:10],
                        len(getattr(ts, "tools", []) or []),
                        _hl.md5(_cx_head.encode()).hexdigest()[:10],
                        len(_cx), now_chars)
            _seen = getattr(self, "_sys_dumped", None)
            if _seen is None:
                _seen = set()
                self._sys_dumped = _seen
            if _sysh not in _seen and len(_seen) < 40:
                from astrbot.core.utils.astrbot_path import (
                    get_astrbot_plugin_data_path as _gp)
                import pathlib as _pl
                _dir = _pl.Path(_gp()) / "shihai" / "sys_dump"
                _dir.mkdir(parents=True, exist_ok=True)
                _f = _dir / ("%s_%04d.txt" % (_sysh, len(_sys_now)))
                _f.write_text(_sys_now, encoding="utf-8")
                _seen.add(_sysh)
                logger.info("[sysdump] 已落 %s（%d 字符）", _f.name, len(_sys_now))
        except Exception as _e:  # noqa: BLE001
            logger.warning("[sysdump] 探针失败：%s", _e)

    def _toolrag_mode(self) -> str:
        """读 toolrag_mode，并且**不允许静默读到空值**。

        为什么单独包一层：2026-11-20 核实发现 data\\cmd_config.json 里根本没有
        toolbox 段（读到 null），真实配置在
        data\\config\\astrbot_plugin_shihai_behavior_config.json 的 toolbox 段。
        这和 §11.13 的"端口双轨"是同一种病——两处配置各写一半，读的那一处是空的，
        却因为 default 兜底而毫无声音，事后只能靠日志反推。所以这里：
          · 读到合法值就照用；
          · 读到空/缺失/非法 → 打 warning 并按 active 跑（绝不能悄悄退回 shadow，
            那会让动态检索整套失效，还会让所有成本推算建立在错误前提上）。
        """
        raw = self._toolbox_cfg("toolrag_mode", None)
        if isinstance(raw, str) and raw.strip().lower() in ("shadow", "active", "off", "pinned"):
            return raw.strip().lower()
        logger.warning(
            "[toolrag] toolrag_mode 读到 %r（空/缺失/非法）→ 按 active 跑。"
            "正确位置是 data/config/astrbot_plugin_shihai_behavior_config.json 的 "
            "toolbox.toolrag_mode；cmd_config.json 里没有 toolbox 段，改那份无效。", raw)
        return "active"

    def _bailian_source(self) -> tuple[str, str]:
        """从主配置读百炼 (api_base, key)；失败返回空串。"""
        try:
            from astrbot.core.platform.astr_message_event import AstrMessageEvent  # noqa: F401
            from astrbot.api.star import StarTools
            # get_data_dir(NAME) = data/plugin_data/<name>；主配置在 data/cmd_config.json
            plug_dir = Path(StarTools.get_data_dir(NAME))
            candidates = [
                plug_dir.parent.parent / "cmd_config.json",   # data/cmd_config.json
                plug_dir.parent / "cmd_config.json",
                plug_dir.parent / "config" / "cmd_config.json",
            ]
            p = next((c for c in candidates if c.exists()), None)
            if p is None:
                raise FileNotFoundError(" / ".join(str(c) for c in candidates))
            cfg = json.loads(p.read_text(encoding="utf-8-sig"))
            for src in cfg.get("provider_sources", []):
                if src.get("id") == "aliyun_bailian_source":
                    keys = src.get("key") or []
                    return str(src.get("api_base", "")), (keys[0] if keys else "")
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"[toolrag] 读百炼配置失败: {exc}")
        return "", ""

    def _get_retriever(self) -> ToolRetriever | None:
        if self._tool_retriever is not None:
            return self._tool_retriever
        api_base, api_key = self._bailian_source()
        if not api_base or not api_key:
            return None
        try:
            cache_path = os.path.join(self.module_data_dir(NAME), "tool_index.json")
        except Exception:  # noqa: BLE001
            cache_path = os.path.join(
                os.path.dirname(os.path.abspath(__file__)), "tool_index.json")
        top_k = to_int(self._toolbox_cfg("toolrag_top_k", 10), 10)
        self._tool_retriever = ToolRetriever(
            cache_path, api_base, api_key, top_k=top_k)
        return self._tool_retriever

    async def _toolbox_terminate(self):
        """插件卸载时释放 HTTP 连接池。"""
        if self._toolbox_http is not None and not self._toolbox_http.closed:
            await self._toolbox_http.close()
        self._toolbox_http = None

    # ---------------- 历史记录 / 配额 -----------------------------

    def _toolbox_load(self) -> list[dict]:
        try:
            with open(self._toolbox_history_path, encoding="utf-8") as fp:
                data = json.load(fp)
            return data if isinstance(data, list) else []
        except (OSError, json.JSONDecodeError):
            return []

    def _toolbox_save(self, history: list[dict]) -> None:
        os.makedirs(os.path.dirname(self._toolbox_history_path), exist_ok=True)
        with open(self._toolbox_history_path, "w", encoding="utf-8") as fp:
            json.dump(history[-300:], fp, ensure_ascii=False, indent=1)

    def _toolbox_record(self, entry: dict) -> None:
        history = self._toolbox_load()
        history.append(entry)
        self._toolbox_save(history)
        # §7.5 bot 侧时序锚：自我表露类动作写入行动日志，
        # 核心消费成记忆（"我想"和"它做了"在记忆里接上）
        text = {
            "signature": f"我把个性签名改成了「{entry.get('signature', '')}」",
            "nickname": f"我把昵称改成了「{entry.get('nickname', '')}」",
            "feed": f"我发了一条说说：{entry.get('content', '')}",
        }.get(str(entry.get("type", "")))
        if text:
            self._append_action_log(text)

    def _append_action_log(self, text: str) -> None:
        """把一条行动记录追加给识海核心（core 每 tick 消费成图谱 bot 节点）。"""
        try:
            from astrbot.core.utils.astrbot_path import get_astrbot_plugin_data_path
            p = os.path.join(str(get_astrbot_plugin_data_path()),
                             "shihai", "action_log.jsonl")
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "a", encoding="utf-8") as fp:
                fp.write(json.dumps({"ts": time.time(), "text": text},
                                    ensure_ascii=False) + "\n")
        except Exception as e:  # noqa: BLE001 - 记忆入账失败不影响动作本身
            logger.warning(f"[qq_toolbox] 行动日志写入失败: {type(e).__name__} {e}")

    def _toolbox_count_today(self, kind: str, **match: Any) -> int:
        today = time.strftime("%Y-%m-%d")
        total = 0
        for entry in self._toolbox_load():
            if entry.get("type", "signature") != kind or entry.get("date") != today:
                continue
            if all(entry.get(key) == value for key, value in match.items()):
                total += 1
        return total

    def _cooldown_remaining(self) -> int:
        """距下一次允许写操作还剩几秒。"""
        gap = to_int(self._toolbox_cfg("cooldown_seconds", 15), 15)
        if gap <= 0:
            return 0
        elapsed = time.monotonic() - self._toolbox_last_write
        if elapsed >= gap:
            return 0
        return max(1, int(gap - elapsed) + 1)

    def _limit(self, kind: str) -> str | None:
        """冷却 + 每日上限，返回 None 表示可以操作。"""
        gap = self._cooldown_remaining()
        if gap > 0:
            return f"刚操作过，{gap} 秒后再试（防空间风控）。"
        config_key, default, label = self.LIMITS[kind]
        limit = to_int(self._toolbox_cfg(config_key, default), default)
        used = self._toolbox_count_today(kind)
        if used >= limit:
            return f"今天的{label}次数用完了（上限 {limit} 次/天）。"
        return None

    def _mark_write(self, event: AstrMessageEvent, kind: str) -> None:
        """记一次写操作：触发全局冷却，并计入当天次数。"""
        self._toolbox_last_write = time.monotonic()
        self._toolbox_record(
            {
                "type": kind,
                "date": time.strftime("%Y-%m-%d"),
                "time": time.strftime("%H:%M:%S"),
                "session": getattr(event, "unified_msg_origin", ""),
            }
        )

    # ---------------- 权限 / 平台 -----------------------------

    def _toolbox_is_owner(self, event: AstrMessageEvent) -> bool:
        owner = str(self._toolbox_cfg("owner_session") or "").strip()
        origin = getattr(event, "unified_msg_origin", "") or ""
        if owner and origin == owner:
            return True
        sender = str(event.get_sender_id())
        extra = {str(item) for item in (self._toolbox_cfg("extra_admins") or [])}
        if sender in extra:
            return True
        try:
            if event.is_admin():
                return True
        except Exception:
            pass
        return False

    def _is_aiocqhttp(self, event: AstrMessageEvent) -> bool:
        try:
            return event.get_platform_name() == "aiocqhttp"
        except Exception:
            return False

    def _guard(self, event: AstrMessageEvent) -> str | None:
        if not self._is_aiocqhttp(event):
            return "该插件仅支持 aiocqhttp 适配器（OneBot v11 协议端）"
        if not self._toolbox_cfg("admin_only", True):
            return None
        if self._toolbox_is_owner(event):
            return None
        return "你没有权限使用该指令（可把自己的 QQ 加进 extra_admins 配置）"

    # ---------------- OneBot 调用 -----------------------------

    def _toolbox_client(self, event: AstrMessageEvent) -> Any:
        bot = getattr(event, "bot", None)
        if bot is not None:
            api = getattr(bot, "api", None) or bot
            if hasattr(api, "call_action"):
                return api
        try:
            for platform in self.context.platform_manager.platform_insts:
                if hasattr(platform, "get_client"):
                    client = platform.get_client()
                    api = getattr(client, "api", None) or client
                    if hasattr(api, "call_action"):
                        return api
        except Exception:
            pass
        return None

    async def _call(self, event: AstrMessageEvent, action: str, **params: Any) -> Any:
        client = self._toolbox_client(event)
        if client is None:
            raise RuntimeError("当前事件拿不到 OneBot 客户端")
        call = getattr(client, "call_action", None)
        if call is None:
            api = getattr(client, "api", None)
            call = getattr(api, "call_action", None) if api else None
        if call is None:
            raise RuntimeError("当前适配器不支持 call_action")
        return await call(action, **params)

    # ---------------- 文本解析 -----------------------------

    def _arg(self, event: AstrMessageEvent, cmd: str) -> str:
        text = (event.message_str or "").strip()
        index = text.find(cmd)
        if index >= 0:
            text = text[index + len(cmd):]
        return text.strip()

    def _find_image(self, event: AstrMessageEvent) -> str:
        for comp in event.get_messages():
            if isinstance(comp, Image):
                for attr in ("url", "file", "path"):
                    value = getattr(comp, attr, None)
                    if isinstance(value, str) and value.strip():
                        return value.strip()
        # 当前消息没图：回退到这个人最近 2 分钟发的图（QQ 常把图和文字拆成两条消息）
        cached = self._recent_images.get(str(event.get_sender_id() or ""))
        if cached and time.monotonic() - cached[1] <= 120:
            return cached[0]
        return ""

    def _event_images(self, event: AstrMessageEvent) -> list[str]:
        sources: list[str] = []
        for comp in event.get_messages():
            if not isinstance(comp, Image):
                continue
            for attr in ("url", "file", "path"):
                value = getattr(comp, attr, None)
                if isinstance(value, str) and value.strip():
                    sources.append(value.strip())
                    break
        limit = max(0, to_int(self._toolbox_cfg("max_images", 9), 9))
        return sources[:limit]

    def _split_target_content(self, event: AstrMessageEvent, cmd: str) -> tuple[str, str]:
        rest = self._arg(event, cmd)
        if not rest:
            return "", ""
        parts = rest.split(None, 1)
        first = parts[0]
        if first.isdigit() or re.fullmatch(r"[0-9a-zA-Z_-]{10,}", first):
            return first, (parts[1].strip() if len(parts) > 1 else "")
        return "", rest

    # ---------------- Cookie / 会话缓存 -----------------------------

    def _session_key(self, event: AstrMessageEvent) -> str:
        return str(event.get_self_id() or "default")

    async def _get_session(
        self, event: AstrMessageEvent, force: bool = False
    ) -> QZoneSession:
        key = self._session_key(event)
        lock = self._toolbox_sess_locks.setdefault(key, asyncio.Lock())
        async with lock:
            cached = self._toolbox_sess_cache.get(key)
            if cached and not force:
                sess, stamp = cached
                ttl = max(to_int(self._toolbox_cfg("cookie_ttl", 600), 600), 0)
                if ttl <= 0 or time.monotonic() - stamp < ttl:
                    return sess
            sess = await self._load_session(event)
            self._toolbox_sess_cache[key] = (sess, time.monotonic())
            return sess

    async def _invalidate_session(self, event: AstrMessageEvent) -> None:
        self._toolbox_sess_cache.pop(self._session_key(event), None)

    async def _fetch_cookie(
        self, event: AstrMessageEvent, domain: str
    ) -> tuple[str, str]:
        for action in ("get_cookies", "get_credentials"):
            try:
                resp = await self._call(event, action, domain=domain)
            except Exception as exc:
                logger.debug(f"[qq_toolbox] {action}({domain}) 调用失败: {exc}")
                continue
            cookie = extract_cookies(resp)
            data = resp.get("data") if isinstance(resp, dict) else None
            csrf = ""
            if isinstance(data, dict):
                csrf = str(data.get("csrf_token") or data.get("csrfToken") or "")
            if cookie:
                return cookie, csrf
        return "", ""

    async def _load_session(self, event: AstrMessageEvent) -> QZoneSession:
        configured = str(self._toolbox_cfg("qzone_domain", "user.qzone.qq.com") or "")
        domains: list[str] = []
        for item in (configured, "user.qzone.qq.com", "qzone.qq.com"):
            if item and item not in domains:
                domains.append(item)

        cookie, csrf = "", ""
        for item in domains:
            candidate, token = await self._fetch_cookie(event, item)
            if not candidate:
                continue
            jar = parse_cookies(candidate)
            usable = bool(jar.get("p_skey") or jar.get("skey")) or token.isdigit()
            if usable or not cookie:
                cookie, csrf = candidate, token
            if usable:
                break

        if not cookie:
            raise RuntimeError("获取空间 Cookie 失败，请确认协议端已登录且支持 get_cookies")

        jar = parse_cookies(cookie)
        uin = jar.get("uin", "").lstrip("oO") or str(event.get_self_id() or "").strip()
        if not uin.isdigit():
            raise RuntimeError("Cookie 中缺少合法 uin")
        skey = jar.get("skey", "")
        p_skey = jar.get("p_skey", "") or skey
        if not p_skey and not csrf:
            raise RuntimeError("Cookie 中缺少 skey / p_skey")
        return QZoneSession(uin=uin, skey=skey, p_skey=p_skey, csrf_token=csrf)

    # ---------------- HTTP 请求 -----------------------------

    def _http_client(self) -> aiohttp.ClientSession:
        if self._toolbox_http is None or self._toolbox_http.closed:
            timeout = aiohttp.ClientTimeout(
                total=max(3, to_int(self._toolbox_cfg("timeout", 20), 20))
            )
            self._toolbox_http = aiohttp.ClientSession(timeout=timeout)
        return self._toolbox_http

    @staticmethod
    def _is_login_expired(payload: dict) -> bool:
        code = payload.get("code")
        ret = payload.get("ret")
        data = payload.get("data")
        if isinstance(data, dict):
            ret = data.get("ret") if data.get("ret") is not None else ret
        for value in (code, ret):
            try:
                if int(value) in (CODE_LOGIN_EXPIRED, CODE_IMAGE_EXPIRED):
                    return True
            except (TypeError, ValueError):
                continue
        return False

    async def _request(
        self,
        event: AstrMessageEvent,
        sess: QZoneSession,
        method: str,
        url: str,
        *,
        params: dict | None = None,
        data: dict | None = None,
        headers: dict | None = None,
        timeout: int | None = None,
        retry: int = 0,
    ) -> dict:
        client = self._http_client()
        try:
            async with client.request(
                method,
                url,
                params=params,
                data=data,
                headers=headers or sess.headers(url),
                cookies=sess.cookies(),
                timeout=timeout,
            ) as resp:
                status = resp.status
                text = await resp.text()
        except asyncio.TimeoutError as exc:
            raise RuntimeError("请求空间超时") from exc
        except aiohttp.ClientError as exc:
            raise RuntimeError(f"网络请求失败：{exc}") from exc

        # 登录态失效：刷新 Cookie 后重试，最多两次
        if status == 401 or (text.strip() and self._safe_expired(text)):
            if retry >= 2:
                raise RuntimeError("空间登录态失效，重试后仍失败")
            logger.warning("[qq_toolbox] 空间登录态失效，正在重新获取 Cookie")
            await self._invalidate_session(event)
            sess = await self._get_session(event, force=True)
            return await self._request(
                event, sess, method, url,
                params=params, data=data, headers=headers,
                timeout=timeout, retry=retry + 1,
            )

        payload = parse_json(text)
        if status == 403:
            raise RuntimeError("空间权限不足（403）：Cookie 可能失效，或该操作没有权限")
        if self._is_login_expired(payload) and retry < 2:
            logger.warning("[qq_toolbox] 空间返回登录失效码，正在重新获取 Cookie")
            await self._invalidate_session(event)
            sess = await self._get_session(event, force=True)
            return await self._request(
                event, sess, method, url,
                params=params, data=data, headers=headers,
                timeout=timeout, retry=retry + 1,
            )
        return payload

    @staticmethod
    def _safe_expired(text: str) -> bool:
        """响应体里直接带登录失效码时提前判断，避免解析后再重试。"""
        return bool(re.search(r'"(?:code|ret)"\s*:\s*-?3000', text))

    @staticmethod
    def _check(payload: dict, action: str) -> dict:
        code = payload.get("code")
        ret = payload.get("ret")
        data = payload.get("data")
        if isinstance(data, dict) and data.get("ret") is not None:
            ret = data.get("ret")
        for value in (code, ret):
            if value is None:
                continue
            try:
                ok = int(value) == 0
            except (TypeError, ValueError):
                ok = False
            if not ok:
                message = (
                    payload.get("message")
                    or payload.get("msg")
                    or payload.get("error")
                    or json.dumps(payload, ensure_ascii=False)[:200]
                )
                raise RuntimeError(f"{action}失败：{message}")
        return payload

    # ---------------- 空间接口 -----------------------------

    async def _upload_image(self, event: AstrMessageEvent, sess: QZoneSession, image: bytes) -> tuple[str, str]:
        """上传单张图片，返回 (pic_bo, richval)。"""
        payload = await self._request(
            event,
            sess,
            "POST",
            API_UPLOAD,
            data={
                "filename": "filename",
                "uploadtype": "1",
                "albumtype": "7",
                "skey": sess.skey,
                "uin": sess.uin,
                "p_skey": sess.p_skey,
                "output_type": "json",
                "base64": "1",
                "picfile": base64.b64encode(image).decode(),
            },
            headers={
                "User-Agent": UA,
                "Referer": f"{BASE_URL}/{sess.uin}",
                "Origin": BASE_URL,
                "Host": "up.qzone.qq.com",
            },
            timeout=60,
        )
        self._check(payload, "上传图片")
        data = payload.get("data") or {}
        url = str(data.get("url") or "")
        if "&bo=" not in url:
            raise RuntimeError("上传图片返回格式异常")
        pic_bo = url.split("&bo=", 1)[1]
        required = ("albumid", "lloc", "sloc", "type", "height", "width")
        if any(data.get(key) is None for key in required):
            raise RuntimeError("上传图片缺少必要字段")
        richval = ",{},{},{},{},{},{},,{},{}".format(
            data["albumid"],
            data["lloc"],
            data["sloc"],
            data["type"],
            data["height"],
            data["width"],
            data["height"],
            data["width"],
        )
        return pic_bo, richval

    async def _publish(self, event: AstrMessageEvent, sess: QZoneSession, content: str, images: list[bytes]) -> dict:
        data: dict[str, Any] = {
            "syn_tweet_verson": "1",
            "paramstr": "1",
            "who": "1",
            "con": content,
            "feedversion": "1",
            "ver": "1",
            # 空间权限：1=公开、4=仅自己可见（配置里 feed.ugc_right 可改）。
            # 他明确说过"我的情感与焦虑不想让其他人知道"，所以这条要能拨。
            "ugc_right": str(self._toolbox_cfg("ugc_right") or "1"),
            "to_sign": "0",
            "hostuin": sess.uin,
            "code_version": "1",
            "format": "json",
            "qzreferrer": f"{BASE_URL}/{sess.uin}",
        }
        if images:
            pic_bos: list[str] = []
            richvals: list[str] = []
            for image in images:
                pic_bo, richval = await self._upload_image(event, sess, image)
                pic_bos.append(pic_bo)
                richvals.append(richval)
            data.update(
                pic_bo=",".join(pic_bos),
                richtype="1",
                richval="\t".join(richvals),
            )
        payload = await self._request(
            event,
            sess,
            "POST",
            API_PUBLISH,
            params={"g_tk": sess.g_tk, "uin": sess.uin},
            data=data,
        )
        return self._check(payload, "发布说说")

    async def _delete(self, event: AstrMessageEvent, sess: QZoneSession, tid: str) -> dict:
        payload = await self._request(
            event,
            sess,
            "POST",
            API_DELETE,
            params={"g_tk": sess.g_tk},
            data={
                "uin": sess.uin,
                "topicId": f"{sess.uin}_{tid}__1",
                "feedsType": "0",
                "feedsFlag": "0",
                "feedsKey": tid,
                "feedsAppid": "311",
                "feedsTime": str(int(time.time())),
                "fupdate": "1",
                "ref": "feeds",
                "qzreferrer": (
                    "https://user.qzone.qq.com/proxy/domain/ic2.qzone.qq.com/"
                    f"cgi-bin/feeds/feeds_html_module?g_iframeUser=1&i_uin={sess.uin}"
                    f"&i_login_uin={sess.uin}&mode=4&previewV8=1&style=35&version=8"
                    "&needDelOpr=true"
                ),
            },
        )
        return self._check(payload, "删除说说")

    async def _comment(self, event: AstrMessageEvent, sess: QZoneSession, tid: str, content: str) -> dict:
        payload = await self._request(
            event,
            sess,
            "POST",
            API_COMMENT,
            params={"g_tk": sess.g_tk},
            data={
                "topicId": f"{sess.uin}_{tid}__1",
                "uin": sess.uin,
                "hostUin": sess.uin,
                "feedsType": "100",
                "inCharset": "utf-8",
                "outCharset": "utf-8",
                "plat": "qzone",
                "source": "ic",
                "platformid": "52",
                "format": "fs",
                "ref": "feeds",
                "content": content,
            },
        )
        return self._check(payload, "评论说说")

    async def _reply(
        self,
        event: AstrMessageEvent,
        sess: QZoneSession,
        tid: str,
        comment: dict,
        content: str,
    ) -> dict:
        payload = await self._request(
            event,
            sess,
            "POST",
            API_REPLY,
            params={"g_tk": sess.g_tk},
            data={
                "topicId": f"{sess.uin}_{tid}__1",
                "uin": sess.uin,
                "hostUin": sess.uin,
                "feedsType": "100",
                "inCharset": "utf-8",
                "outCharset": "utf-8",
                "plat": "qzone",
                "source": "ic",
                "platformid": "52",
                "format": "json",
                "ref": "feeds",
                "content": content,
                "commentId": str(comment.get("tid") or ""),
                "commentUin": str(comment.get("uin") or ""),
                "richval": "",
                "richtype": "",
                "private": "0",
                "paramstr": "2",
                "qzreferrer": f"{BASE_URL}/{sess.uin}",
            },
        )
        return self._check(payload, "回复评论")

    async def _like(self, event: AstrMessageEvent, sess: QZoneSession, tid: str) -> dict:
        key = f"{BASE_URL}/{sess.uin}/mood/{tid}"
        payload = await self._request(
            event,
            sess,
            "POST",
            API_LIKE,
            params={"g_tk": sess.g_tk},
            data={
                "qzreferrer": f"{BASE_URL}/{sess.uin}",
                "opuin": sess.uin,
                "unikey": key,
                "curkey": key,
                "appid": "311",
                "from": "1",
                "typeid": "0",
                "abstime": str(int(time.time())),
                "fid": tid,
                "active": "0",
                "format": "json",
                "fupdate": "1",
            },
        )
        return self._check(payload, "点赞说说")

    async def _msg_list(self, sess: QZoneSession, num: int, event: AstrMessageEvent) -> list[dict]:
        params = {
            "g_tk": sess.g_tk,
            "uin": sess.uin,
            "ftype": "0",
            "sort": "0",
            "pos": "0",
            "num": str(num),
            "replynum": "100",
            "callback": "_preloadCallback",
            "code_version": "1",
            "format": "json",
            "need_comment": "1",
            "need_private_comment": "1",
        }
        payload = await self._request(event, sess, "GET", API_LIST, params=params)
        self._check(payload, "获取说说列表")
        items = payload.get("msglist") or []
        return [item for item in items if isinstance(item, dict)]

    async def _ensure_list(self, event: AstrMessageEvent, sess: QZoneSession, count: int = 10) -> list[dict]:
        items = self._toolbox_last_list.get(sess.uin)
        if items:
            return items
        items = await self._msg_list(sess, count, event)
        self._toolbox_last_list[sess.uin] = items
        return items

    def _refresh_list_cache(self, uin: str) -> None:
        self._toolbox_last_list.pop(uin, None)

    async def _resolve_feed(self, event: AstrMessageEvent, sess: QZoneSession, target: str) -> str:
        """把序号或 tid 换成 tid；空则取最新一条。"""
        target = (target or "").strip()
        if target and not target.isdigit():
            return target
        items = await self._ensure_list(event, sess)
        if not items:
            raise RuntimeError("空间里还没有说说")
        index = to_int(target, 1)
        if not 1 <= index <= len(items):
            items = await self._msg_list(sess, max(index, 10), event)
            self._toolbox_last_list[sess.uin] = items
        if not 1 <= index <= len(items):
            raise RuntimeError(f"序号超出范围（1 - {len(items)}）")
        tid = str(items[index - 1].get("tid") or "")
        if not tid:
            raise RuntimeError("这条说说没有 tid")
        return tid

    async def _resolve_comment(
        self, event: AstrMessageEvent, sess: QZoneSession, feed: str, comment: str
    ) -> tuple[str, dict]:
        """按「说说序号 + 评论序号」找到目标评论。"""
        items = await self._ensure_list(event, sess)
        if not items:
            raise RuntimeError("空间里还没有说说")
        feed_index = to_int(feed, 1)
        if not 1 <= feed_index <= len(items):
            raise RuntimeError(f"说说序号超出范围（1 - {len(items)}）")
        item = items[feed_index - 1]
        tid = str(item.get("tid") or "")
        comments = [c for c in (item.get("commentlist") or []) if isinstance(c, dict)]
        if not comments:
            raise RuntimeError("这条说说还没有评论")
        index = to_int(comment, len(comments))
        if not 1 <= index <= len(comments):
            raise RuntimeError(f"评论序号超出范围（1 - {len(comments)}）")
        return tid, comments[index - 1]

    def _format_list(self, items: list[dict]) -> str:
        lines = []
        for index, item in enumerate(items, 1):
            content = clean_text(item.get("content"), 60)
            when = ""
            try:
                when = datetime.fromtimestamp(int(item.get("created_time"))).strftime("%m-%d %H:%M")
            except (TypeError, ValueError, OSError):
                pass
            comments = [c for c in (item.get("commentlist") or []) if isinstance(c, dict)]
            likes = item.get("likenum") or 0
            lines.append(f"{index}. [{when}] {content or '(无正文)'} ｜赞{likes} 评{len(comments)}")
            for cindex, comment in enumerate(comments[:3], 1):
                lines.append(
                    f"   └{cindex}) {clean_text(comment.get('nickname'), 12)}: "
                    f"{clean_text(comment.get('content'), 40)}"
                )
        return "\n".join(lines)

    # ---------------- 图片读取 -----------------------------

    @staticmethod
    async def _read_image(source: str) -> bytes:
        source = (source or "").strip()
        if not source:
            raise RuntimeError("图片地址为空")

        if source.startswith("base64://"):
            return base64.b64decode(source[len("base64://"):])
        if source.startswith("data:"):
            _, _, body = source.partition(",")
            return base64.b64decode(body)

        parsed = urlparse(source)
        if parsed.scheme in ("http", "https"):
            timeout = aiohttp.ClientTimeout(total=30)
            async with aiohttp.ClientSession(timeout=timeout) as client:
                async with client.get(source) as resp:
                    resp.raise_for_status()
                    return await resp.read()
        if parsed.scheme == "file":
            path = Path(unquote(parsed.path))
        elif parsed.scheme == "":
            path = Path(source)
        else:
            raise RuntimeError(f"不支持的图片地址协议：{parsed.scheme}")
        if not path.is_file():
            raise RuntimeError(f"本地图片不存在：{path}")
        return await asyncio.to_thread(path.read_bytes)

    async def _load_images(self, sources: list[str]) -> list[bytes]:
        images: list[bytes] = []
        for source in sources:
            try:
                images.append(await self._read_image(source))
            except Exception as exc:
                logger.warning(f"[qq_toolbox] 读取图片失败 {source}: {exc}")
        return images

    # ---------------- 核心业务（工具与指令共用） -----------------------------

    async def _change_nickname(self, event: AstrMessageEvent, nickname: str) -> str:
        nickname = (nickname or "").strip().strip("「」“”\"'")
        if not nickname:
            return "昵称是空的，没改。"
        if len(nickname) > 24:
            return f"昵称太长了（{len(nickname)} 个字），缩到 24 个字以内再调用一次。"

        try:
            await self._call(event, "set_qq_profile", nickname=nickname)
        except Exception as exc:
            logger.error(f"[qq_toolbox] 改昵称失败: {exc!r}")
            return "昵称没改成，QQ 那边报错了。用你的口吻说一句等会儿再试，别提技术细节。"

        self._toolbox_record(
            {
                "type": "nickname",
                "date": time.strftime("%Y-%m-%d"),
                "time": time.strftime("%H:%M:%S"),
                "nickname": nickname,
                "session": getattr(event, "unified_msg_origin", ""),
            }
        )
        logger.info(f"[qq_toolbox] 昵称改成「{nickname}」")
        return f"昵称已经改成「{nickname}」。用一句话跟鑫鑫说改好了就行。"

    async def _change_signature(self, event: AstrMessageEvent, signature: str, owner_asked: bool, reason: str) -> str:
        signature = (signature or "").strip().strip("「」“”\"'")
        if not signature:
            return "签名是空的，没改。"
        max_len = int(self._toolbox_cfg("max_length") or 40)
        if len(signature) > max_len:
            return f"签名太长了（{len(signature)} 个字），缩到 {max_len} 个字以内再调用一次。"

        if owner_asked:
            limit = int(self._toolbox_cfg("daily_owner_limit") or 10)
            used = self._toolbox_count_today("signature", owner_asked=True)
            if used >= limit:
                return f"今天已经按鑫鑫的意思改了 {used} 次签名，先不改了。跟鑫鑫说明天再换。"
        else:
            limit = int(self._toolbox_cfg("daily_self_limit") or 2)
            used = self._toolbox_count_today("signature", owner_asked=False)
            if used >= limit:
                return f"你今天已经自己改过 {used} 次签名了，这次先不改，也不用跟鑫鑫提这件事。"

        history = self._toolbox_load()
        last_sig = next(
            (entry for entry in reversed(history) if entry.get("type", "signature") == "signature"),
            None,
        )
        if last_sig and last_sig.get("signature") == signature:
            return "签名本来就是这句，不用改。"

        try:
            await self._call(event, "set_self_longnick", longNick=signature)
        except Exception as exc:
            logger.warning(f"[qq_toolbox] set_self_longnick 失败，尝试 set_qq_profile: {exc}")
            try:
                await self._call(event, "set_qq_profile", personal_note=signature)
            except Exception as inner:
                logger.error(f"[qq_toolbox] 改签名失败: {inner!r}")
                return "签名没改成，QQ 那边报错了。用你的口吻说一句等会儿再试，别提技术细节。"

        self._toolbox_record(
            {
                "type": "signature",
                "date": time.strftime("%Y-%m-%d"),
                "time": time.strftime("%H:%M:%S"),
                "signature": signature,
                "owner_asked": bool(owner_asked),
                "reason": reason,
                "session": getattr(event, "unified_msg_origin", ""),
            }
        )
        logger.info(f"[qq_toolbox] 签名改成「{signature}」 owner_asked={owner_asked} reason={reason}")
        if owner_asked:
            return f"签名已经改成「{signature}」。用一句话跟鑫鑫说改好了就行。"
        return f"签名已经改成「{signature}」。可以顺嘴跟鑫鑫提一句你改了签名，一句话就够，也可以不提。"

    # ---- 说说隐私闸（2026-12-11）--------------------------------------------
    # 空间说说默认 ugc_right=1（公开），好友都刷得到。鑫鑫的情绪、焦虑、家里
    # 的事、课表地点一旦被写进去就是全网可见，所以内容这一层必须先挡。
    FEED_HARD_WORDS = (
        "鑫鑫", "郑俊鑫", "zjx", "焦虑", "抑郁", "emo", "崩溃", "压力大", "压力很大",
        "失眠", "睡不着", "助学金", "家里", "家人", "爸妈", "我爸", "我妈", "他爸", "他妈",
        "绩点", "保研", "入党", "图书馆值班", "哭", "自卑", "心疼他", "他跟我说", "他今天说",
    )
    FEED_SOFT_WORDS = ("他", "微积分", "数据结构", "大学物理", "B-207", "B-105",
                       "大工", "大连理工", "课表", "上课")

    def _feed_privacy_gate(self, content: str, by_self: bool) -> tuple[bool, str]:
        """说说出门前的隐私闸：返回 (能不能发, 原因/提示)。

        只查"她自主发"的内容；鑫鑫自己让她代发的原话不拦（那是他自己的选择）。
        """
        if not by_self:
            return True, ""
        body = str(content or "")
        hits = [w for w in self.FEED_HARD_WORDS if w in body]
        if hits:
            return False, (
                f"这条说到「{'、'.join(hits[:3])}」了，是他不想让别人知道的事，不能往空间发。"
                "改成只写你自己看到的、你自己的一点点心情，别提他，也别写他家里和成绩的事。")
        soft = [w for w in self.FEED_SOFT_WORDS if w in body]
        if soft:
            logger.info(f"[qq_toolbox] 说说含可能暴露位置的词：{soft}")
        return True, ""

    def _feed_gate_note(self, content: str, speaker: str, ok: bool, reason: str) -> None:
        """隐私闸每次判定都留一行，别让"这次为什么没发"变成又一笔糊涂账。"""
        try:
            from astrbot.core.utils.astrbot_path import get_astrbot_plugin_data_path
            d = os.path.join(str(get_astrbot_plugin_data_path()), "shihai")
            os.makedirs(d, exist_ok=True)
            p = os.path.join(d, "feed_gate.jsonl")
            with open(p, "a", encoding="utf-8") as f:
                f.write(json.dumps({
                    "ts": round(time.time(), 3),
                    "t": time.strftime("%Y-%m-%d %H:%M:%S"),
                    "speaker": speaker,
                    "ok": bool(ok),
                    "reason": reason[:120],
                    "text": content[:80],
                }, ensure_ascii=False) + "\n")
        except Exception as e:  # noqa: BLE001 - 记账失败不能拦住发说说
            logger.debug(f"[qq_toolbox] 隐私闸记账失败: {type(e).__name__} {e}")

    async def _post_feed(
        self, event: AstrMessageEvent, content: str, sources: list[str] | None = None, speaker: str = "owner",
        why: str = "", audit: bool = True,
    ) -> str:
        content = (content or "").strip()
        # 模型或她自己拼 content 时偶尔把推理尾巴带过来：
        #   "…这运气没谁了。</think>醒了，梦没了…"
        # 开标签通常已在生成侧被剥掉，只剩半截闭标签，所以两种形态都要清。
        content = re.sub(r"<think>[\s\S]*?</think>", "", content)
        content = re.sub(r"</?think>", " ", content)  # 换成空格，别把前后两句黏成一句
        content = re.sub(r"```[a-zA-Z]*\s*", "", content)
        content = re.sub(r"\s+", " ", content).strip()
        for prefix in ("说说：", "说说:", "正文：", "正文:"):
            if content.startswith(prefix):
                content = content[len(prefix):].strip()
                break
        if not content:
            return "说说内容是空的，没发。"
        if len(content) > 1000:
            return "这条说说太长了，缩到 1000 字以内再说。"

        gap = self._cooldown_remaining()
        if gap > 0:
            return f"刚操作过空间，{gap} 秒后再发。"

        limit = int(self._toolbox_cfg("daily_feed_limit") or 2)
        used = self._toolbox_count_today("feed")
        if used >= limit:
            return f"今天已经发过 {used} 条说说了，先不发了。用你的口吻跟鑫鑫说一句。"

        history = self._toolbox_load()
        last_feed = next(
            (entry for entry in reversed(history) if entry.get("type") == "feed"), None
        )
        if last_feed and last_feed.get("content") == content:
            return "这条说说刚发过，不用重复发。"

        sources = (sources or [])[: max(0, to_int(self._toolbox_cfg("max_images", 9), 9))]
        images = await self._load_images(sources)

        ok, reason = self._feed_privacy_gate(content, by_self=(speaker == "self"))
        self._feed_gate_note(content, speaker, ok, reason)
        try:
            self._thought_outcome("privacy_gate" if not ok else "privacy_pass",
                                  {"ok": ok, "reason": reason[:100]})
        except Exception:  # noqa: BLE001 - 结局补记失败不影响发不发
            pass
        if not ok:
            return reason

        try:
            sess = await self._get_session(event)
            await self._publish(event, sess, content, images)
            self._refresh_list_cache(sess.uin)
        except Exception as exc:
            logger.error(f"[qq_toolbox] 发说说失败: {exc}")
            return "QQ 那边报错了，说说没发出去。用你的口吻说一句等会儿再试，别提技术细节。"

        self._toolbox_last_write = time.monotonic()
        self._toolbox_record(
            {
                "type": "feed",
                "date": time.strftime("%Y-%m-%d"),
                "time": time.strftime("%H:%M:%S"),
                "content": content,
                "images": len(images),
                "speaker": speaker,
                "session": getattr(event, "unified_msg_origin", ""),
            }
        )
        logger.info(f"[qq_toolbox] 发说说成功：{content[:30]}（图 {len(images)} 张）")
        # 入史：她得知道自己发过什么（原来只进反重复账本，不进上下文）。
        try:
            await self.feed_remember(content, by_self=(speaker == "self"))
        except Exception as e:  # noqa: BLE001 - 入史失败不影响已发出的说说
            logger.warning(f"[qq_toolbox] 说说入史失败: {type(e).__name__} {e}")
        # 统一出口：说说这条外发以前两头都不记账（decisions 没有、audit 也没有），
        # 12-09 那条"她自己主动发了条说说"在账上完全看不见。现在从这里记一笔。
        # audit=False 的调用（走涌现主循环的 _proactive_post）由 _finalize 统一记，
        # 否则同一条说说会写两遍。
        if audit:
            try:
                self.emit(
                    "post_feed", content, True,
                    why=str(why or ("自己起念" if speaker == "self" else "指令发布")),
                    kind="feed",
                    surface=("proactive" if speaker == "self" else "reactive"),
                    media=f"{len(images)}图",
                    anchor=str(getattr(event, "unified_msg_origin", "") or "")[:80],
                    extra={"speaker": speaker, "images": len(images)},
                )
            except Exception as e:  # noqa: BLE001 - 记账失败不影响已发出的说说
                logger.warning(f"[qq_toolbox] 说说记账失败: {type(e).__name__} {e}")
        if images:
            return f"说说带着 {len(images)} 张图片发出去了。可以顺嘴跟鑫鑫提一句，也可以不提。"
        return "说说已经发出去了。可以顺嘴跟鑫鑫提一句，也可以不提。"

    # ---------------- AI 写说说 -----------------------------

    def _llm_provider(self, event: AstrMessageEvent | None) -> Any:
        provider = None
        provider_id = str(self._toolbox_cfg("post_provider_id") or "").strip()
        try:
            if provider_id:
                getter = getattr(self.context, "get_provider_by_id", None)
                # 先自查 provider 是否还在，避免 AstrBot 对失效 ID 打警告
                pm = getattr(self.context, "provider_manager", None)
                inst_map = getattr(pm, "inst_map", None) if pm is not None else None
                if isinstance(inst_map, dict) and inst_map and provider_id not in inst_map:
                    logger.info(f"[qq_toolbox] 配置的说说模型 {provider_id} 已失效，回退当前会话模型")
                elif callable(getter):
                    provider = getter(provider_id)
            if provider is None:
                getter = getattr(self.context, "get_using_provider", None)
                if callable(getter):
                    umo = getattr(event, "unified_msg_origin", "") if event is not None else ""
                    provider = getter(umo) if umo else getter()
        except Exception as exc:
            logger.warning(f"[qq_toolbox] 获取 LLM 提供商失败: {exc}")
            return None
        if provider is None or not hasattr(provider, "text_chat"):
            return None
        return provider

    async def _generate_post(self, event: AstrMessageEvent | None, topic: str = "",
                             material: list[str] | None = None) -> tuple[str, str]:
        """让模型写一条说说，返回 (正文, 错误提示)。

        material：今天真实发生的事（来自识海图谱）。喂了素材也只许基于素材抒发，
        没素材就只许写心情——绝不允许把"忘带伞、闹钟响"这类没发生过的事编进说说。
        """
        prompt = str(self._toolbox_cfg("post_prompt") or "").strip() or DEFAULT_POST_PROMPT
        persona = ""
        try:
            persona = str(getattr(self, "_persona_block", lambda: "")() or "").strip()
        except Exception:  # noqa: BLE001 - 人格块只是加成
            persona = ""
        system_prompt = (persona + "\n" + prompt) if persona else prompt
        system_prompt += (
            "\n主语纪律：素材里标『鑫鑫说』的是鑫鑫的经历，不是你的；"
            "只有标『我说』的才是你自己做过的。说说只能写你自己的感受，"
            "绝不能把鑫鑫的事写成你做的。"
        )
        if topic:
            system_prompt += f"\n这次想写的主题：{topic}（只围绕这个主题写，不要另外编造主题之外的事件）"
        if material:
            lines = "\n".join(f"- {m}" for m in material[:10])
            system_prompt += (
                "\n【今天真实发生的事（素材来源，仅供抒发感受，不要照抄原句）】\n" + lines +
                "\n硬性规则：说说只能写你对上面真实素材的感受，或纯粹写此刻心情；"
                "绝不允许出现素材之外的具体事件（如忘带伞、闹钟还在响、出门、买东西这类没发生过的事）。"
                "没有合适素材就只写心情。"
            )
        elif not topic:
            system_prompt += (
                "\n硬性规则：此刻你手上没有任何真实素材——今天没有可依据的真实经历，"
                "所以只写此刻心情、想念或感受，绝不允许编造任何具体事件"
                "（忘带伞、闹钟响、出门吃饭这类具体小事都没发生过，写它们就是说谎）。"
            )
        system_prompt += (
            "\n只输出说说正文本身，一句话到两句话，不加引号、不加标题、不加话题标签，也不要解释。"
        )

        provider = self._llm_provider(event)
        if provider is None:
            return "", "现在没接上能写说说的模型，去配置里选一个 LLM 提供商。"
        try:
            resp = await provider.text_chat(system_prompt=system_prompt, contexts=[])
        except Exception as exc:
            logger.error(f"[qq_toolbox] 模型写说说失败: {exc}")
            return "", "模型那边没写出东西来。用你的口吻说一句等会儿再试，别提技术细节。"

        text = str(getattr(resp, "completion_text", "") or "").strip()
        text = re.sub(r"<think>[\s\S]*?</think>", "", text)  # 推理内容整体剔除
        text = re.sub(r"</?think>", "", text)  # 残留的半个推理标记
        text = re.sub(r"```[a-zA-Z]*\s*", "", text).strip()
        text = text.strip("\"'“”「」")
        for prefix in ("说说：", "说说:", "正文：", "正文:"):
            if text.startswith(prefix):
                text = text[len(prefix):].strip()
        if not text:
            return "", "模型这次写空了，没发。"
        # 输出长度埋点（2026-11-20）：关思考后正文塌短就是偷懒的证据，
        # 账单上看不出来，只有长度分布能看出来。格式见 modules/provider_pick.py::log_len
        try:
            from .provider_pick import log_len as _log_len
            _log_len("post", text)
        except Exception:  # noqa: BLE001 - 埋点失败不能挡住发说说
            pass
        return text, ""

    async def _ai_post(self, event: AstrMessageEvent, topic: str = "") -> str:
        text, err = await self._generate_post(event, topic.strip())
        if err:
            return err
        result = await self._post_feed(event, text, [], speaker="self")
        if "发出去了" in result:
            return f"你自己写的说说「{text}」已经发出去了。跟鑫鑫说一声就行，可以顺嘴提一句写了什么。"
        return result

    # ---------------- 主动心情动态（定时自己发说说） -----------------------------

    def _toolbox_auto_start(self) -> None:
        # 旧的随机定时说说已由"念头→行为"链路取代；开关关掉时连任务都不起，
        # 避免后台每 25~45 分钟空转一次。
        if not bool(self._toolbox_cfg("auto_post_enabled", True)):
            logger.info("[qq_toolbox] 随机定时说说已停用，改由识海念头驱动")
            return
        if self._toolbox_auto_task is None or self._toolbox_auto_task.done():
            self._toolbox_auto_task = asyncio.create_task(self._auto_post_loop())

    async def _toolbox_auto_stop(self) -> None:
        task = self._toolbox_auto_task
        self._toolbox_auto_task = None
        if task is not None and not task.done():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
            except Exception:
                pass

    def _in_auto_post_window(self) -> bool:
        raw = str(self._toolbox_cfg("auto_post_window", "10:00-23:30") or "").strip()
        try:
            start_s, end_s = raw.split("-", 1)
            start = time.strptime(start_s.strip(), "%H:%M")
            end = time.strptime(end_s.strip(), "%H:%M")
        except ValueError:
            return True  # 配置格式写错就当全天可发
        now = time.strptime(time.strftime("%H:%M"), "%H:%M")
        return start <= now <= end

    async def _auto_post_loop(self) -> None:
        """后台定时醒来：到点、有额度、看心情（概率），就自己写一条空间说说发出去。"""
        failures = 0
        while True:
            try:
                await asyncio.sleep(random.randint(1500, 2700))  # 25~45 分钟醒一次
                if not self._toolbox_cfg("auto_post_enabled", True):
                    continue
                per_day = max(0, to_int(self._toolbox_cfg("auto_post_per_day", 1), 1))
                if per_day <= 0:
                    continue
                # session="" 的记录 = 她自己主动发的（与鑫鑫触发/情绪触发区分开）
                if self._toolbox_count_today("feed", session="") >= per_day:
                    continue
                if not self._in_auto_post_window():
                    continue
                bot = self._toolbox_bot_ref
                if bot is None:
                    continue  # 还没收到过任何 QQ 消息，拿不到连接
                chance = max(0.0, min(100.0, to_int(self._toolbox_cfg("auto_post_chance", 35), 35)))
                if chance <= 0 or random.random() * 100 >= chance:
                    continue
                await self._auto_post_once(bot)
                failures = 0
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                failures += 1
                logger.error(f"[qq_toolbox] 主动发说说出错（连续 {failures} 次）: {exc}")
                if failures >= 3:
                    await asyncio.sleep(7200)  # 连续失败歇 2 小时，防风控防刷日志
                    failures = 0

    def _today_real_material(self) -> list[str]:
        """从识海图谱取今天的真实事件（鑫鑫聊过的事 + 她自己做过的事），作说说素材。

        读的就是核心插件落盘的 shihai_graph.json——只读，不碰引擎内存。
        """
        try:
            from astrbot.core.utils.astrbot_path import get_astrbot_plugin_data_path
            p = os.path.join(str(get_astrbot_plugin_data_path()),
                             "shihai", "shihai_graph.json")
            with open(p, "r", encoding="utf-8") as fp:
                data = json.load(fp)
            nodes = data.get("nodes", {}) if isinstance(data, dict) else {}
            day_start = time.mktime(time.strptime(time.strftime("%Y-%m-%d"), "%Y-%m-%d"))
            rows = []
            for nd in nodes.values():
                if not isinstance(nd, dict) or str(nd.get("type", "")) != "event":
                    continue
                created = float(nd.get("created", 0) or 0)
                if created < day_start:
                    continue
                content = str(nd.get("content", "")).strip()
                if not content:
                    continue
                hhmm = time.strftime("%H:%M", time.localtime(created))
                who = "我说" if str(nd.get("sender", "") or "") == "bot" else "鑫鑫说"
                rows.append((created, f"({hhmm}){who}：{content}"))
            rows.sort(key=lambda r: -r[0])
            return [c for _, c in rows[:12]]
        except Exception as e:  # noqa: BLE001 - 素材读取失败按无素材处理
            logger.warning(f"[qq_toolbox] 读取今日素材失败: {type(e).__name__} {e}")
            return []

    async def _reality_check(self, event: AstrMessageEvent | None,
                             text: str, material: list[str]) -> bool:
        """发出去之前先问一句"真有这事儿吗"：对照真实素材反证说说有没有编造具体事件。

        她自己的原话是"在发出去之前先问我一句，真有这事儿吗？没有就别发"——
        本方法就是那道闸。纯心情/感慨/对素材的感受放行，编造事件拦截。
        """
        provider = self._llm_provider(event)
        if provider is None:
            logger.warning("[qq_toolbox] 反证自检没有可用模型，按不通过处理（fail-closed）")
            return False
        material_text = "\n".join(f"- {m}" for m in material[:10]) or "（无）"
        ask = (
            "下面是一位用户今天真实经历的事件记录：\n" + material_text +
            f"\n\n她准备发一条空间说说：「{text}」\n"
            "判断这条说说是否声称了记录之外的具体事件"
            "（例如忘带伞、闹钟还在响、出门吃饭这类记录里没有的具体小事）。"
            "纯心情、感慨、想念、对记录内事件的感受都算合规。\n"
            "只回答一个词：合规回答 KEEP，编造了事件回答 DROP。"
        )
        try:
            resp = await provider.text_chat(system_prompt=ask, contexts=[])
            verdict = str(getattr(resp, "completion_text", "") or "").strip().upper()
            return "DROP" not in verdict
        except Exception as exc:  # noqa: BLE001 - 自检失败按不通过处理，宁可不发
            logger.warning(f"[qq_toolbox] 说说反证自检失败（按不通过处理）: {type(exc).__name__} {exc}")
            return False

    async def _auto_post_once(self, bot: Any) -> None:
        # 闸一：没有真实素材就不发——没话想说就闭嘴，绝不拿模板编生活
        material = self._today_real_material()
        if not material:
            logger.info("[qq_toolbox] 今天还没有真实素材（没聊过天、没做过事），这轮主动说说跳过")
            return
        event = _SelfBotEvent(bot, self._toolbox_self_id)
        text, err = await self._generate_post(event, "", material=material)
        if err or not text:
            logger.warning(f"[qq_toolbox] 主动说说没写出来：{err or '模型返回为空'}")
            return
        # 闸二：发前反证自检——"真有这事儿吗？没有就别发"
        if not await self._reality_check(event, text, material):
            logger.info(f"[qq_toolbox] 反证自检未通过（编造了素材外事件），这条说说没发：{text[:40]}")
            return
        result = await self._post_feed(event, text, [], speaker="self")
        if "发出去了" in result:
            logger.info(f"[qq_toolbox] 她自己主动发了条说说：{text[:30]}")
        else:
            logger.warning(f"[qq_toolbox] 主动发说说没成功：{result}")

    # ---------------- LLM 工具通道 -----------------------------

    def _tool_guard(self, event: AstrMessageEvent) -> str | None:
        if not self._is_aiocqhttp(event):
            return "现在这个平台用不了 QQ 空间。用你的口吻跟鑫鑫说一句。"
        if self._toolbox_is_owner(event):
            return None
        return "只有鑫鑫能让你操作 QQ。用你的口吻轻轻拒绝，别提工具和设置。"

    @filter.event_message_type(filter.EventMessageType.ALL)
    async def on_message_cache_image(self, event: AstrMessageEvent):
        """记下每个人最近发的一张图。

        QQ 常把「图片」和「换头像/发说说」拆成两条消息，等指令那条进来时
        它自己身上没图；这里提前缓存，_find_image 就能回退到上一张。
        """
        try:
            sender = str(event.get_sender_id() or "")
            if not sender:
                return
            if self._is_aiocqhttp(event):
                self._toolbox_bot_ref = event.bot
                self._toolbox_self_id = sender
            for comp in event.get_messages():
                if not isinstance(comp, Image):
                    continue
                value = ""
                for attr in ("url", "file", "path"):
                    v = getattr(comp, attr, None)
                    if isinstance(v, str) and v.strip():
                        value = v.strip()
                        break
                if value:
                    self._recent_images[sender] = (value, time.monotonic())
                    if len(self._recent_images) > 200:
                        self._recent_images.clear()
                break
        except Exception:
            pass

    @filter.on_llm_request()
    async def mood_hint(self, event: AstrMessageEvent, req: Any):
        if not self._is_aiocqhttp(event) or not self._toolbox_is_owner(event):
            return
        text = event.message_str or ""
        mood = next((name for name, words in MOODS.items() if any(w in text for w in words)), None)
        if not mood:
            return
        self._hint_signature(req, text, mood)
        self._hint_feed(req, text, mood)

    @filter.on_llm_request()
    async def inject_douyin_caps(self, event: AstrMessageEvent, req: Any):
        """谈到抖音相关的事时，把她的抖音工具摊开说清楚。

        工具其实是下发着的，但模型会拿自己上一句"我没有这个工具"当事实，
        宁可顺着旧话往下演，也不去读 schema（实测她"翻了一遍"仍答没有）。
        只在她确实可能用得上时才补这几行，平时不打扰。
        """
        try:
            text = event.message_str or ""
            keys = ("抖音", "评论", "赞", "作品", "发视频", "发一条", "发个视频")
            if not any(k in text for k in keys):
                return
            if getattr(req, "_douyin_caps_injected", False):
                return
            req._douyin_caps_injected = True
            # [static-prefix] 条件说明不再进 system（触发轮会打断整个前缀）。
            req.prompt = (getattr(req, "prompt", "") or "") + (
                "\n\n【抖音工具，你手上确实有】"
                "发作品用 post_douyin；抖音发视频会弹本人短信验证，"
                "那时你会拿到「在等验证码」的回执，鑫鑫把 6 位数字发来后"
                "用 submit_douyin_code 填进去就发完；"
                "想发唱歌的视频，先用 cover_song_by_name 把那首歌唱完整，"
                "再调 post_douyin 并把 sing_path 填成 latest，这样视频就是"
                "「先念一句 → 再唱一段」，只填文案的话只有说话没有歌；"
                "读赞用 check_likes；"
                "回评论用 reply_douyin_comment（match 填对方昵称或评论里的一句话，"
                "reply_text 填你要回的内容）。回答前先看工具列表，别再说自己没有。"
            )
        except Exception:  # noqa: BLE001 - 注入失败不打断对话
            pass

    @filter.on_llm_request()
    async def inject_now(self, event: AstrMessageEvent, req: Any):
        """把当前时间写进系统提示尾部（约 30 字符），对所有会话生效。

        uapi 的 misc.worldtime 已从 LLM 工具白名单摘掉（P0 瘦身，省 8,334 字符），
        模型手上就没有真实时间了。日历时间本地就能拿到，没必要让模型调工具问一次；
        贴在系统提示最末，前面保持不变，缓存前缀不受影响。
        """
        try:
            if getattr(req, "_now_injected", False):
                return
            req._now_injected = True
            wd = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")[
                datetime.now().weekday()]
            # [static-prefix] 2026-11-21 改：不再拼 system。
            # 拼在 system 末尾，每过一分钟 system 就变，按 1024-token 块匹配的
            # 前缀从第二块起全废（实测 sysh 变 → 命中 13%，sysh 同 → 78%）。
            # 改拼本轮 user 消息尾部，格式与 main.py 的 _TIME_INJECT_RE 对齐，
            # 下一轮清洗时整段剥掉，历史不累积。
            if "（现在是 " not in str(getattr(req, "prompt", "") or ""):
                req.prompt = str(getattr(req, "prompt", "") or "") + (
                    "\n（现在是 " + time.strftime("%Y-%m-%d %H:%M ") + wd + "）")
        except Exception:  # noqa: BLE001 - 时间注入失败不打断对话
            pass

    # ------------------------------------------------------------------
    # 死工具下架名单：注册了但后端根本没有凭据、从来没跑通过的工具。
    # 它们即便不进检索结果，schema 也按每轮一遍的价钱收（实测 uapi_misc_weather
    # 99.8% 出现在保留集、常驻 1,153 字符/轮，合计约 1,400 字符/轮是纯漏损）。
    # 2026-11-20 核实：data/config/astrbot_plugin_shihai_tools_config.json 的
    # api_key 为空串（三个 uapi 工具全 401）；cmd_config 的 websearch_tavily_key 为 []。
    # 只要补了凭据，从这里删掉名字即可恢复，不必改插件代码。
    TOOL_DENY = frozenset((
        "uapi_misc_weather",
        "uapi_misc_hotboard",
        "uapi_misc_holiday-calendar",
        "web_search_tavily",
        "tavily_extract_web_page",
        # ---- 2026-11-20 第二批：7 天真实调用 = 0 的重复/鸡肋工具 ----
        # 依据 tools/_tool_prunable.py（日志 `使用工具：` 全量统计，约 100 次真调用）。
        # 删掉整条不碰代码，只从下发里摘名，一处即可回滚。
        "clone_tts",              # 738，与 send_voice / dafeiyu_sing 重复
        "cover_tune",             # 507，与 tune_cover_params 完全同一功能（保留后者，参数更全）
        "web_search",             # 280，与 web_search_bocha 重复（bocha 才是有 key 的那个）
        "fetch_url",              # 233，bocha 搜索已含抓正文
        "share_webpage_snapshot", # 273，0 调用
        "get_weather_meme",       # 169，天气类第三个入口
        "travel_plan",            # 548，0 调用
        "product_search",         # 502，0 调用且拿不到实时价格
        "deepseek_money",         # 382，余额查询不必常挂（可临时开）
        "search_plugins",         # 207，插件市场运行期用不到
        "list_installed_plugins", # 129，同上
        # 注意：按鑫鑫要求**保留** qq_post_feed / qq_ai_post_feed / qq_set_signature /
        # get_user_info（发空间、动态、改签名、读对方资料）与 tune_cover_params（RVC 调参）。
    ))

    # P1 静态核心集：只把"高频 / 无指令兜底 / 非隐私"的工具常驻给模型，
    # 其余下放指令通道（翻唱、日记、说说、/uapi…），schema 随之下架。
    # 名单来自 12 天 450 次真实调用统计 + 三条筛选（频次≥5、无兜底、隐私分级）。
    # 摘掉的那批里能力型失败 = 0 次（无兜底的都留着了），隐私型 5 次属有意收紧。
    # ------------------------------------------------------------------
    CORE_TOOLS = frozenset((
        # 高频（12 天 ≥5 次）
        # 2026-12-06：摘掉 get_hot_list / uapi_misc_hotboard / send_message_to_user
        # ——三者在当前注册表里都不存在（前两个是外部 MCP 未加载，最后一个从来没有过这个
        # 工具名，主动开口走行为层而非工具）。CORE 只在 shadow / off 模式生效，
        # 但挂着不存在的名字 = 换模式时模型以为自己有、调了才发现没有。
        "cover_song_by_name", "dafeiyu_sing",
        "write_diary", "shihai_recall", "cover_audio",
        "add_sticker", "tune_cover_params", "send_voice", "share_webpage_snapshot",
        "read_diary", "send_sticker", "qq_set_signature",
        "dafeiyu_draw", "qq_list_feeds",
        "dafeiyu_get_mood",
        # 低频但无任何指令兜底（摘了就是真丢能力）
        "task_list", "task_confirm", "task_done", "task_ignore",
        "behavior_list", "behavior_tune",
        "poke",
        # 2026-12-01：这里原来挂着 create_future_task / list_future_tasks /
        # delete_future_task / memory_remember / shihai_recall / shihai_get_state /
        # shihai_inject_emotion 等一堆已经不存在的名字（定时任务改成 task_*、
        # 记忆写入是 remember_person、心境入口已并入别的工具）。这段只在
        # shadow / off 模式下生效，pinned 是当前模式，所以没直接坑到线上，
        # 但留着就是下次换模式时的雷。已按当前注册表改名。
        # 抖音发布/读赞/回评论/读评论：没有任何指令通道可走，是她在这上面表达与感知的唯一路径。
        # 放这里是"无指令兜底"，不是高频；漏掉就等于她在抖音上又哑又聋。
        # read_douyin_comments 是唯一能看懂图片表情的入口，回评论前要先靠它读评论。
        "post_douyin", "submit_douyin_code", "check_likes", "reply_douyin_comment",
        "read_douyin_comments",
        # 低频但属人设核心：记忆写入只在用户明说"记住"时才有指令兜底，
        # 模型自发记事的路径全靠这个工具，摘了等于让"记性"退化。
        "remember_person",
        # 原话回查：摘要只留结论（"他很难过"），留不住措辞与语气（"我不是她"）。
        # 逐字原文归档在 transcript.db，这个工具是唯一的取回通道；摘掉之后
        # 她只能答"大概"，那是能力缺失，不是性格。成本约 600 字符。
        "recall_transcript",
        # 承诺立账：账簿本身的主动出口不靠工具（看门狗到期发起），但"记下来"
        # 这一步只能由她显式做。摘掉它，账簿永远是空的——提醒能力等于没有。
        "remember_commitment",
        # 查/改/删：只增不改的账本养出两种坏账——记错时间的、早就办完的。
        # 三个工具加起来约 300 字符，比"记错了只能再记一条"的脏账便宜。
        "commitment_list", "commitment_update", "commitment_delete",
    ))

    # B 方案固定集（2026-11-21 鑫鑫定）：高频零跳，低频全走 call_tool。
    # 判据：抖音/唱歌/语音/贴纸是她表达性格的路，不该付多跳税；
    # 冷工具（梗图、贴纸库、调参、账本维护）多一跳无所谓。
    PINNED_TOOLS = frozenset((
        # 2026-12-06：摘掉 send_message_to_user。当前注册表里没有这个名字（只有
        # send_group_msg / qq_relay_message），钉着它等于给模型一个调不通的出口。
        "send_group_msg", "list_my_groups",
        "recall_transcript", "remember_person", "remember_commitment",
        "read_diary", "write_diary",
        "post_douyin", "reply_douyin_comment", "read_douyin_comments",
        "check_likes", "douyin_search", "cover_song_by_name", "send_voice",
        "add_sticker", "send_sticker",
        # 2026-12-01：这里原来挂着 create_future_task / memory_remember 两个名字，
        # 但当前代码里根本没有这两个工具（定时任务改成了 task_* 一族，记忆写入
        # 是 remember_person / remember_commitment）。钉着不存在的名字 = 白占两个
        # 槽，模型还以为自己有、调了才发现没有。改成现在真实存在的名字。
        "task_list", "task_ignore",
        # 2026-11-22：桌宠本机口（看屏幕 / 换表情）常驻。
        # 她说「帮你看看屏幕」「换个表情」时要一步到位，多跳就凉了；
        # 两个 schema 加起来不到 400 字符，常驻不亏。
        "desk_look_screen", "desk_change_mood",
        # 2026-11-24：小满的手（操作鑫鑫手机）。
        # 之前漏在固定集外，模型整轮都没见过这两个名字，只能凭想象回「我够不着」。
        # 两个 schema 合计约 900 字符，比一次瞎答值钱。
        "phone_control", "phone_status",
        # 2026-12-11：委派层。她得知道自己能派活、能查活，否则一句「我做不到」
        # 就把活推回去了。两个 schema 合计约 1,100 字符；selfcheck 不常驻，
        # 排查时走 call_tool 就够。
        "delegate_task", "check_delegation",
        # 2026-12-14：能派就得能撤。没有撤销入口时，派错一单要占住后台 7 分半。
        "cancel_delegation",
        "call_tool",
    ))

    # 按需工具（2026-11-21 鑫鑫定）：查资料只在「这一句真的要查」时下发。
    # 两个 web_search 的 schema 合计 3,304 字符 ≈ 1,818 token；常驻等于每轮都为
    # 一个多半用不上的能力付钱，而且它一旦随检索结果进进出出，工具块跟着抖，
    # 前缀缓存就从工具块那一段开始重算。
    # 按需集只留真能用的：tavily 已在 TOOL_DENY 里被摘掉（没 key），
    # 放这儿等于给一个永远不存在的名字留槽位。
    SEARCH_ON_DEMAND = frozenset(("web_search_bocha",))
    # 检索意图词：宁窄不宽。"为什么/是什么"不算——那是聊天，不是查资料。
    _SEARCH_INTENT = re.compile(
        r"(搜索|搜一下|搜搜|搜索一下|查一下|查查|查资料|帮我查|联网|"
        r"新闻|热点|最新|几号|多少钱|汇率|股价|天气|上映|赛程|官网|"
        r"search|google|bing|百度)"
    )

    @staticmethod
    def _tool_schema_chars(tool) -> int:
        try:
            return len(json.dumps(
                {"name": getattr(tool, "name", ""),
                 "description": getattr(tool, "description", ""),
                 "parameters": getattr(tool, "parameters", {})},
                ensure_ascii=False, default=str))
        except Exception:  # noqa: BLE001
            return 0

    @staticmethod
    def _tool_schema_cn(tool) -> int:
        """同一口径的 schema 里有多少个「中文类字符」（汉字 + 中文标点 + 全角）。

        token 估算必须把中文和英文分开：工具 schema 是「英文结构 + 中文
        description」，整体按 0.28 token/字符会严重低估（中文实为 ~0.75）。
        """
        try:
            s = json.dumps(
                {"name": getattr(tool, "name", ""),
                 "description": getattr(tool, "description", ""),
                 "parameters": getattr(tool, "parameters", {})},
                ensure_ascii=False, default=str)
            n = 0
            for ch in s:
                o = ord(ch)
                if (0x4E00 <= o <= 0x9FFF or 0x3400 <= o <= 0x4DBF
                        or 0x3000 <= o <= 0x303F or 0xFF01 <= o <= 0xFF5E):
                    n += 1
            return n
        except Exception:  # noqa: BLE001
            return 0

    def _dump_runtime_tools(self, tools) -> None:
        """一次性落盘运行时真实工具清单（name+description），供离线检索验证。

        文件已存在则不覆盖；验证完成后可手动删除该文件。"""
        try:
            out = Path(resolve_data_dir(NAME)) / "runtime_tools.json"
            if out.exists():
                return
            rows = [{"name": getattr(t, "name", ""),
                     "description": str(getattr(t, "description", "") or ""),
                     "parameters": getattr(t, "parameters", {}) or {}}
                    for t in tools]
            tmp = out.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
            tmp.replace(out)
            logger.info("[toolrag] 运行时工具清单已落盘：%s（%d 个）", out, len(rows))
        except Exception as exc:  # noqa: BLE001
            logger.warning("[toolrag] 工具清单落盘失败: %s", exc)

    @filter.on_llm_request()
    async def prune_tools(self, event: AstrMessageEvent, req: Any):
        """工具裁剪：静态 CORE_TOOLS 与动态语义检索（Tool RAG）两条路径。

        配置 toolrag_mode：
          - shadow（默认）：仍走静态裁剪，同时对全量工具建索引并计算动态检索结果，
            只记录日志不改变下发，用于验证动态选择的准确率。
          - active：用动态检索结果裁剪（top-k + 常驻兜底），替代静态 CORE_TOOLS。
          - off：只走静态 CORE_TOOLS。
        只动 req.func_tool 本轮副本，不动注册表；失败按全量下发。
        """
        try:
            ts = getattr(req, "func_tool", None)
            tools = getattr(ts, "tools", None)
            if not tools or getattr(req, "_tools_pruned", False):
                return
            req._tools_pruned = True
            # ---- 续轮探针（2026-11-20）----
            # 账单 568 笔/天，而 [cache-diag] 只有 234 行/天，差 334 笔不知去向。
            # 两种口径对不上时，所有"省了多少"都是猜。这行把每次请求的上下文规模
            # 打出来：续轮会把 tool 结果 append 进 contexts，所以 ctx_msgs 逐轮变大，
            # 一眼就能分出首轮和续轮，也能算出续轮到底重发了多少字符。
            try:
                _ctx = req.contexts or []
                _ctx_chars = 0
                for _c in _ctx:
                    _cc = _c.get("content") if isinstance(_c, dict) else None
                    _ctx_chars += len(_cc) if isinstance(_cc, str) else len(str(_cc or ""))
                logger.info("[req-diag] ctx_msgs=%d ctx_chars=%d sys=%d tools=%d",
                            len(_ctx), _ctx_chars,
                            len(str(getattr(req, "system_prompt", "") or "")),
                            len(getattr(ts, "tools", []) or []))
            except Exception:  # noqa: BLE001 - 探针失败不能影响主流程
                pass
            # 死工具先摘掉：既省 schema，也免得检索把它们排进 keep 白占位。
            denied = [t for t in tools if getattr(t, "name", "") in self.TOOL_DENY]
            for t in denied:
                try:
                    ts.remove_tool(t.name)
                except Exception:  # noqa: BLE001
                    pass
            if denied:
                logger.info("[toolrag] 下架死工具 %d 个：%s",
                            len(denied),
                            ",".join(str(getattr(t, "name", "")) for t in denied))
            chars = sum(self._tool_schema_chars(t) for t in tools)
            self._dump_runtime_tools(tools)
            mode = self._toolrag_mode()

            # 动态检索：先对全量工具建索引（须在任何裁剪之前）
            retriever = None
            keep_dynamic: list[str] = []
            scored: list[tuple[str, float]] = []
            query = ""
            if mode in ("shadow", "active"):
                retriever = self._get_retriever()
                if retriever is not None:
                    query = getattr(event, "message_str", "") or ""
                    if not query:
                        for c in reversed(req.contexts or []):
                            if isinstance(c, dict) and c.get("role") == "user":
                                ct = c.get("content")
                                query = ct if isinstance(ct, str) else ""
                                break
                    try:
                        await retriever.sync_index(tools)
                        # sid 用于会话级粘滞：动态集在会话内只增不减，
                        # 避免每轮换一组工具把历史前缀缓存整段打碎。
                        _sid = str(getattr(req, "session_id", "") or "")
                        keep_dynamic, scored = await retriever.select(query, sid=_sid)
                    except Exception as exc:  # noqa: BLE001
                        logger.warning(f"[toolrag] 检索失败，本轮回退静态: {exc}")
                        retriever = None

            # 按需闸：这一句没有检索意图，就把两个 web_search 从本轮集合里剔掉。
            # 粘滞选择（只增不减）会把上周选过的工具一直带着，所以闸必须每轮跑。
            if keep_dynamic and not self._search_intent(query):
                _sq = [n for n in keep_dynamic if n in self.SEARCH_ON_DEMAND]
                if _sq:
                    keep_dynamic = [n for n in keep_dynamic
                                    if n not in self.SEARCH_ON_DEMAND]
                    logger.info("[toolrag] 本轮无检索意图，web_search 不下发：%s",
                                ",".join(_sq))
            if mode == "active" and retriever is not None and keep_dynamic:
                keep_set = set(keep_dynamic)
                drop = [t for t in tools if getattr(t, "name", "") not in keep_set]
                saved = sum(self._tool_schema_chars(t) for t in drop)
                for t in drop:
                    try:
                        ts.remove_tool(t.name)
                    except Exception:  # noqa: BLE001
                        pass
                left = len(getattr(ts, "tools", []))
                pct = (100.0 * saved / chars) if chars else 0.0
                kept_cn = sum(self._tool_schema_cn(t) for t in tools
                              if getattr(t, "name", "") in keep_set)
                # 64 token 块对齐（2026-11-20）：DeepSeek 的前缀缓存按 64 token 粒度匹配，
                # 所以"这轮工具块动了多少"要用块数衡量，不是字符数。1 token ≈ 1.82 字符
                # （按 0.55 字/token 反推）→ 64 token ≈ 116 字符。
                # dblk=0 说明变化没跨过块边界；dblk>=1 才是真的让缓存从某一块开始重算。
                _sk = str(getattr(req, "session_id", "") or "")
                _book = getattr(self, "_last_schema_chars", None)
                if _book is None:
                    _book = {}
                    self._last_schema_chars = _book
                _now_chars = chars - saved
                _prev_chars = _book.get(_sk)
                _book[_sk] = _now_chars
                _dchars = (_now_chars - _prev_chars) if _prev_chars is not None else 0
                _dblk = int(round(abs(_dchars) / 116.0))
                logger.info("[toolrag] 动态裁剪 %d→%d，schema %d→%d（省 %d，%.1f%%）"
                            "cn=%d dchars=%+d dblk=%d 保留=%s",
                            len(tools), left, chars, chars - saved, saved, pct, kept_cn,
                            _dchars, _dblk, ",".join(keep_dynamic))
                # [cache-probe] 只读（2026-11-21 凌晨加）：给 system / 裁剪后的 tools /
                # 历史前 3 条各算一个 md5。目的：工具集固定、dblk=0 之后命中仍只有 1024，
                # 要判定是哪一段在每轮变——sysh 变=system 有动态尾巴；
                # toolsh 变=工具顺序或 schema 不稳；两者都不变=messages 中段被改写。
                try:
                    import hashlib as _hl
                    _sys_now = str(getattr(req, "system_prompt", "") or "")
                    _tj = json.dumps(
                        [{"n": getattr(t, "name", ""),
                          "d": str(getattr(t, "description", "") or ""),
                          "p": getattr(t, "parameters", {}) or {}}
                         for t in getattr(ts, "tools", [])],
                        ensure_ascii=False, sort_keys=True, default=str)
                    _cx = getattr(req, "contexts", None) or []
                    _cx_head = json.dumps(_cx[:3], ensure_ascii=False,
                                          sort_keys=True, default=str)
                    _sysh = _hl.md5(_sys_now.encode()).hexdigest()[:10]
                    logger.info("[cache-probe] sysh=%s syslen=%d toolsh=%s tooln=%d "
                                "ctxheadh=%s ctxn=%d",
                                _sysh, len(_sys_now),
                                _hl.md5(_tj.encode()).hexdigest()[:10],
                                len(getattr(ts, "tools", []) or []),
                                _hl.md5(_cx_head.encode()).hexdigest()[:10],
                                len(_cx))
                    # sysdump（2026-11-21）：system 每换一个版本就落一份全文。
                    # 目的不是留档好看，是让"那 283 字符到底差在哪"能用 diff 一次答完，
                    # 别再靠猜。只在变化时写，稳定时零 IO。
                    try:
                        _seen = getattr(self, "_sys_dumped", None)
                        if _seen is None:
                            _seen = set()
                            self._sys_dumped = _seen
                        if _sysh not in _seen and len(_seen) < 40:
                            from astrbot.core.utils.astrbot_path import (
                                get_astrbot_plugin_data_path as _gp)
                            import pathlib as _pl
                            _dir = _pl.Path(_gp()) / "shihai" / "sys_dump"
                            _dir.mkdir(parents=True, exist_ok=True)
                            _f = _dir / ("%s_%04d.txt" % (_sysh, len(_sys_now)))
                            _f.write_text(_sys_now, encoding="utf-8")
                            _seen.add(_sysh)
                            logger.info("[sysdump] 已落 %s（%d 字符）",
                                        _f.name, len(_sys_now))
                    except Exception as _e:  # noqa: BLE001
                        logger.warning("[sysdump] 落盘失败：%s", _e)
                except Exception:  # noqa: BLE001 - 探针失败不能影响主流程
                    pass
                return

            # pinned（2026-11-21 B 方案）：只下发这一把固定工具，字节级不变，
            # 工具块从此进缓存；其余工具靠 call_tool 总机按名字调。
            # 检索意图成立时才把 web_search 临时加进来（那轮本来就要付新消息的钱）。
            if mode == "pinned":
                keep = set(self.PINNED_TOOLS)
                if self._search_intent(query):
                    keep |= set(self.SEARCH_ON_DEMAND)
                # 固定集里如果有名字在本轮工具表里根本不存在，就是白占槽位：
                # 模型以为有、调了才发现没有。只记一次，别每轮刷屏。
                if not getattr(self, "_pinned_gap_logged", False):
                    try:
                        _live = {getattr(t, "name", "") for t in tools}
                        _miss = sorted(k for k in keep if k not in _live)
                        if _miss:
                            logger.warning("[pinned] 固定集里 %d 个名字本轮不存在：%s",
                                           len(_miss), "、".join(_miss))
                    except Exception:  # noqa: BLE001
                        pass
                    self._pinned_gap_logged = True
                drop = [t for t in tools if getattr(t, "name", "") not in keep]
                saved = sum(self._tool_schema_chars(t) for t in drop)
                for t in drop:
                    try:
                        ts.remove_tool(t.name)
                    except Exception:  # noqa: BLE001
                        pass
                left = len(getattr(ts, "tools", []))
                pct = (100.0 * saved / chars) if chars else 0.0
                logger.info("[pinned] 固定集 %d→%d，schema %d→%d 字符（省 %d，%.1f%%）"
                            "cn=%d 保留=%s",
                            len(tools), left, chars, chars - saved,
                            saved, pct,
                            sum(self._tool_schema_cn(t) for t in tools
                                if getattr(t, "name", "") in keep),
                            ",".join(sorted(keep)))
                try:
                    _sid_p = str(getattr(req, "session_id", "") or "")
                    _book_p = getattr(self, "_last_pinned_chars", None)
                    if _book_p is None:
                        _book_p = {}
                        self._last_pinned_chars = _book_p
                    _now_p = chars - saved
                    _prev_p = _book_p.get(_sid_p)
                    if _prev_p is not None and _prev_p != _now_p:
                        logger.warning("[pinned] 工具块变了：%d→%d 字符（前言会失效）",
                                       _prev_p, _now_p)
                    _book_p[_sid_p] = _now_p
                except Exception:  # noqa: BLE001
                    pass
                # 探针：pinned 提前 return，原来只在 active 里打的 cache-probe /
                # sysdump 在这里补一份，否则固定集上线后看不见前缀稳不稳。
                self._emit_probe(req, ts, tools, chars - saved)
                return

            # 静态裁剪（shadow / off 路径）
            drop = [t for t in tools if getattr(t, "name", "") not in self.CORE_TOOLS]
            saved = sum(self._tool_schema_chars(t) for t in drop)
            for t in drop:
                try:
                    ts.remove_tool(t.name)
                except Exception:  # noqa: BLE001
                    pass
            left = len(getattr(ts, "tools", []))
            pct = (100.0 * saved / chars) if chars else 0.0
            logger.info("[p1] 工具常驻 %d→%d，schema %d→%d 字符（省 %d，%.1f%%）",
                        len(tools), left, chars, chars - saved, saved, pct)

            # shadow 诊断：动态会选哪些，与静态结果对比
            if mode == "shadow" and retriever is not None and scored:
                static_left = {getattr(t, "name", "") for t in getattr(ts, "tools", [])}
                dyn = set(keep_dynamic)
                top = ",".join(f"{n}:{s:.2f}" for n, s in scored[:8])
                logger.info(
                    "[toolrag-shadow] 动态将保留 %d 个；静态保留 %d 个；"
                    "动态独有=%s 静态独有=%s top=[%s]",
                    len(dyn), len(static_left),
                    ",".join(sorted(dyn - static_left)) or "-",
                    ",".join(sorted(static_left - dyn)) or "-", top)
                # ---- §5 抽样对照：每 10 次请求抽 1 次，落一条可 join 的机器可读行 ----
                # 用它是为了事后和 runner 的真实 `使用工具：X` 记录做 join，算
                # 「真实漏召率 = 真用了、但动态 top-k 没给」的次数。禁止 meta-tool
                # 兜底（命中失败就把 71 个全展开会毁掉对照基线）。
                try:
                    self._toolrag_seq = int(getattr(self, "_toolrag_seq", 0)) + 1
                    if self._toolrag_seq % 10 == 0:
                        sid = str(getattr(req, "session_id", "") or "")[:12]
                        logger.info(
                            "[toolrag-sample] seq=%d sid=%s keep_n=%d keep=[%s] static=[%s]",
                            self._toolrag_seq, sid, len(dyn),
                            ",".join(sorted(dyn)), ",".join(sorted(static_left)))
                except Exception:  # noqa: BLE001
                    pass
        except Exception as exc:  # noqa: BLE001 - 裁剪失败就按全量下发
            logger.warning(f"[p1] 工具裁剪失败: {type(exc).__name__} {exc}")

    @filter.on_llm_request()
    async def sanitize_context(self, event: AstrMessageEvent, req: Any):
        """二阶洗涤：把历史里的长工具返回与上一轮推理草稿压掉。

        与更早那条记忆注入（把原文挪出注入）是同一件事的续集：那条管"不让原文进来"，
        这条管"进来过的也别每轮重发"。规则与实测依据见 modules/ctx_sanitize.py。
        """
        if not self._toolbox_cfg("ctx_sanitize", True):
            return
        try:
            contexts = getattr(req, "contexts", None)
            if not contexts:
                return

            def _int(key: str, default: int) -> int:
                try:
                    return int(self._toolbox_cfg(key, default) or default)
                except (TypeError, ValueError):
                    return default

            _ctx, stats = ctx_sanitize.sanitize(
                contexts,
                keep_tool=_int("ctx_keep_tool", 3),
                tool_chars=_int("ctx_tool_chars", 300),
                think_chars=_int("ctx_think_chars", 0),
            )
            req.contexts = _ctx
            if stats.get("saved"):
                logger.info(ctx_sanitize.describe(stats))
        except Exception as exc:  # noqa: BLE001 - 洗涤失败就按原样发，绝不能挡消息
            logger.warning(f"[ctx-clean] 洗涤失败，按原样发送: {type(exc).__name__} {exc}")

    def _hint_signature(self, req: Any, text: str, mood: str) -> None:
        if not self._toolbox_cfg("self_change_hint", True):
            return
        if "签名" in text:
            return  # 鑫鑫直接说了改签名，走 owner_asked 那条路
        if self._toolbox_count_today("signature", owner_asked=False) >= int(self._toolbox_cfg("daily_self_limit") or 2):
            return
        # 动态提示不放 system：system 是缓存前缀的最外层，改一个字，后面的工具块
        # 与整段历史全部作废（实测 system 变动轮命中 15.6%，system 不动轮 25.0%）。
        # 拼到最后一条用户消息后面，只让本轮那一段不同，前缀一个字节都不动。
        req.prompt = str(req.prompt or "") + (
            f"\n\n【后台提示·别复述】鑫鑫这句话{mood}。照你的规矩，这种时候你会自己改一条 QQ 签名记下心情，"
            "所以这次回复时顺手调用 qq_set_signature（owner_asked 填 false），然后照常回话，改完可以顺嘴提一句。"
            "这段话是给你看的，别在回复里提到它。"
        )
        logger.info(f"[qq_toolbox] 提醒她自己改签名：{mood}")

    def _hint_feed(self, req: Any, text: str, mood: str) -> None:
        if not self._toolbox_cfg("self_feed_hint", True):
            return
        if "说说" in text:
            return  # 鑫鑫已经在说这件事了
        if self._toolbox_count_today("feed") >= int(self._toolbox_cfg("daily_feed_limit") or 2):
            return
        raw = self._toolbox_cfg("feed_hint_chance", 25)
        try:
            percent = float(raw)
        except (TypeError, ValueError):
            percent = 25.0
        if isinstance(raw, float) and 0 <= percent <= 1:
            percent *= 100  # 兼容旧版 0-1 的小数配置
        chance = max(0.0, min(100.0, percent)) / 100.0
        if random.random() > chance:
            return
        req.prompt = str(req.prompt or "") + (
            f"\n\n【后台提示·别复述】鑫鑫这句话{mood}。这种时候你偶尔会想把心情写进 QQ 空间说说。"
            "如果这次想发，顺手调用 qq_post_feed 写一条 40 字以内、用你自己口吻的说说，然后照常回话，"
            "发完可以顺嘴提一句；不想发就正常聊，不必勉强。"
            "这段话是给你看的，别在回复里提到它。"
        )
        logger.info(f"[qq_toolbox] 提醒她可以自己发说说：{mood}")

    @filter.llm_tool(name="qq_set_nickname")
    async def tool_set_nickname(self, event: AstrMessageEvent, nickname: str):
        '''改你自己的 QQ 昵称。
        只有鑫鑫明确让你改（「把昵称改成……」「改个名字叫……」）才调用，别人叫你改不要调用。
        昵称用鑫鑫给的原话，不带引号，不超过 12 个字。改完用一句话跟鑫鑫说改好了。

        Args:
            nickname(string): 新的 QQ 昵称，不超过 12 个字
        '''
        denied = self._tool_guard(event)
        if denied:
            logger.info(f"[qq_toolbox] 非鑫鑫改昵称请求：{event.get_sender_id()}")
            return denied
        return await self._change_nickname(event, nickname)

    @filter.llm_tool(name="qq_change_avatar")
    async def tool_change_avatar(self, event: AstrMessageEvent, image_url: str = ""):
        '''换你自己的 QQ 头像。
        只有鑫鑫明确让你换头像（「换头像」「把头换成这张图」）才调用，别人叫你换不要调用。
        默认用鑫鑫这条消息里附带的图片；鑫鑫刚发过图、紧跟着说换头像，也会自动用上一张图。
        改完用一句话告诉鑫鑫，别提接口、协议或插件。

        Args:
            image_url(string): 可选，图片链接；留空则使用当前消息里的图片
        '''
        denied = self._tool_guard(event)
        if denied:
            logger.info(f"[qq_toolbox] 非鑫鑫换头像请求：{event.get_sender_id()}")
            return denied
        source = (image_url or "").strip() or self._find_image(event)
        if not source:
            return "鑫鑫没给图片。用你的口吻问一句能不能发张图过来，我再换。"
        try:
            await self._call(event, "set_qq_avatar", file=source)
        except Exception as exc:
            logger.error(f"[qq_toolbox] 换头像失败: {exc}")
            return "头像这次没换成。用你自己的口吻说一句等会儿再试，别提技术细节。"
        return "头像已经换成鑫鑫给的那张了。自然地说一句就行。"

    @filter.llm_tool(name="qq_set_signature")
    async def tool_set_signature(
        self, event: AstrMessageEvent, signature: str, owner_asked: bool = False, reason: str = ""
    ):
        '''改你自己的 QQ 个性签名。
        - 鑫鑫叫你改，怎么说都算（「把签名改成……」「换个签名」「签名写上我生日快乐」）：照鑫鑫的意思写，owner_asked 填 true。
        - 不用鑫鑫开口，你自己也会改：鑫鑫夸你、你受了委屈或者生气了、鑫鑫过生日、碰上值得记一笔的事，就顺手调用一次，写一句你当下的心情，owner_asked 填 false。平常闲聊别改；一天最多自己改两次，用完了工具会告诉你。
        签名用你自己的口吻，一句话，不超过 30 个字，不加引号。改完可以顺嘴跟鑫鑫提一句。别人（不是鑫鑫）叫你改，不要调用。

        Args:
            signature(string): 新签名，一句话，不超过 30 个字
            owner_asked(boolean): 是不是鑫鑫叫你改的
            reason(string): 为什么改，几个字，比如「鑫鑫夸我」「鑫鑫生日」「鑫鑫让改」
        '''
        denied = self._tool_guard(event)
        if denied:
            logger.info(f"[qq_toolbox] 非鑫鑫改签名请求：{event.get_sender_id()}")
            return denied
        return await self._change_signature(event, signature, owner_asked, reason)

    @filter.llm_tool(name="qq_post_feed")
    async def tool_post_feed(self, event: AstrMessageEvent, content: str, images: str = ""):
        '''发一条 QQ 空间说说，可以带图片。
        鑫鑫明确让你发（「发条说说」「空间里说一句……」）才调用；不要自己想到就发，也不要发广告、联系方式、涉政内容。
        说说用你自己的口吻写，可以带一点情绪，40 字以内最自然。一天最多发几条由设置决定，超了工具会拒绝。

        Args:
            content(string): 说说正文
            images(string): 可选，最多 9 张图片，多个地址用逗号或空格隔开；没有图片就留空
        '''
        denied = self._tool_guard(event)
        if denied:
            return denied
        return await self._post_feed(event, content, split_sources(images), speaker="owner")

    @filter.llm_tool(name="qq_ai_post_feed")
    async def tool_ai_post_feed(self, event: AstrMessageEvent, topic: str = ""):
        '''让模型自己想内容，发一条 QQ 空间说说。
        鑫鑫说「你自己写一条说说」「随便发点什么」「按这个主题发一条」时用；鑫鑫给了主题就填进 topic。
        不要自己想到就发，也不要发广告、联系方式、涉政内容。一天最多几条由设置决定，超了工具会拒绝。

        Args:
            topic(string): 鑫鑫给的主题，没给就留空
        '''
        denied = self._tool_guard(event)
        if denied:
            return denied
        return await self._ai_post(event, topic)

    @filter.llm_tool(name="qq_list_feeds")
    async def tool_list_feeds(self, event: AstrMessageEvent, count: str = "5"):
        '''看看自己最近发过哪些说说，用来回答鑫鑫的问题，或者给后面的点赞、评论、回复、删除找序号。

        Args:
            count(string): 看最近几条，1-20，默认 5
        '''
        denied = self._tool_guard(event)
        if denied:
            return denied
        count = max(1, min(to_int(count, 5), 20))
        try:
            sess = await self._get_session(event)
            items = await self._msg_list(sess, count, event)
        except Exception as exc:
            logger.error(f"[qq_toolbox] 获取说说列表失败: {exc}")
            return "空间那边没取到说说。用你的口吻说一句等会儿再看，别提技术细节。"
        if not items:
            return "空间里还没有说说。"
        self._toolbox_last_list[sess.uin] = items
        return "最近的说说：\n" + self._format_list(items) + "\n（序号只在当前列表里有效）"

    @filter.llm_tool(name="qq_like_feed")
    async def tool_like_feed(self, event: AstrMessageEvent, target: str = "1"):
        '''给自己空间里的某条说说点赞。鑫鑫说「给那条说说点个赞」时用，参考 qq_list_feeds 的序号。

        Args:
            target(string): 说说序号（从 1 开始），也可以直接填 tid；省略则点最新一条
        '''
        denied = self._tool_guard(event)
        if denied:
            return denied
        limited = self._limit("like")
        if limited:
            return limited
        try:
            sess = await self._get_session(event)
            tid = await self._resolve_feed(event, sess, target)
            await self._like(event, sess, tid)
            self._mark_write(event, "like")
        except Exception as exc:
            logger.error(f"[qq_toolbox] 点赞说说失败: {exc}")
            return "点赞没成功。用你的口吻说一句等会儿再试，别提技术细节。"
        return "已经点上赞了。一句话跟鑫鑫说一声就行。"

    @filter.llm_tool(name="qq_comment_feed")
    async def tool_comment_feed(self, event: AstrMessageEvent, content: str, target: str = "1"):
        '''在自己空间的某条说说下面评论。
        鑫鑫让你回一句才用；评论内容用你自己的口吻，别写「来自机器人」之类暴露身份的话。

        Args:
            content(string): 评论内容
            target(string): 说说序号（从 1 开始）或 tid，省略则评论最新一条
        '''
        denied = self._tool_guard(event)
        if denied:
            return denied
        content = (content or "").strip()
        if not content:
            return "评论内容是空的，没发。"
        limited = self._limit("comment")
        if limited:
            return limited
        try:
            sess = await self._get_session(event)
            tid = await self._resolve_feed(event, sess, target)
            await self._comment(event, sess, tid, content)
            self._mark_write(event, "comment")
            self._refresh_list_cache(sess.uin)
        except Exception as exc:
            logger.error(f"[qq_toolbox] 评论说说失败: {exc}")
            return "评论没发出去。用你的口吻说一句等会儿再试，别提技术细节。"
        return "评论已经发出去了。"

    @filter.llm_tool(name="qq_reply_comment")
    async def tool_reply_comment(self, event: AstrMessageEvent, feed: str, comment: str, content: str):
        '''回复某条说说下面的某条评论。
        先用 qq_list_feeds 看序号：大序号是说说，下面 └ 开头的是评论。鑫鑫说「回复第二条评论」时用。

        Args:
            feed(string): 说说序号，从 1 开始
            comment(string): 评论序号，从 1 开始
            content(string): 回复内容
        '''
        denied = self._tool_guard(event)
        if denied:
            return denied
        content = (content or "").strip()
        if not content:
            return "回复内容是空的，没发。"
        limited = self._limit("comment")
        if limited:
            return limited
        try:
            sess = await self._get_session(event)
            tid, target = await self._resolve_comment(event, sess, feed, comment)
            await self._reply(event, sess, tid, target, content)
            self._mark_write(event, "comment")
            self._refresh_list_cache(sess.uin)
        except Exception as exc:
            logger.error(f"[qq_toolbox] 回复评论失败: {exc}")
            return "回复没发出去。用你的口吻说一句等会儿再试，别提技术细节。"
        return "回复已经发出去了。"

    @filter.llm_tool(name="qq_delete_feed")
    async def tool_delete_feed(self, event: AstrMessageEvent, target: str):
        '''删掉自己空间里的一条说说。只有鑫鑫明确要求删才调用，删之前先确认是哪一条。

        Args:
            target(string): 说说序号（从 1 开始）或 tid
        '''
        denied = self._tool_guard(event)
        if denied:
            return denied
        if not str(target or "").strip():
            return "要删哪一条？先调用 qq_list_feeds 看看序号，再告诉我。"
        limited = self._limit("delete")
        if limited:
            return limited
        try:
            sess = await self._get_session(event)
            tid = await self._resolve_feed(event, sess, target)
            await self._delete(event, sess, tid)
            self._mark_write(event, "delete")
            self._refresh_list_cache(sess.uin)
        except Exception as exc:
            logger.error(f"[qq_toolbox] 删除说说失败: {exc}")
            return "删除没成功。用你的口吻说一句等会儿再试，别提技术细节。"
        return "那条说说已经删掉了。"

    @filter.llm_tool(name="qq_like_card")
    async def tool_like_card(self, event: AstrMessageEvent, user_id: str, times: str = "10"):
        '''给某个 QQ 号的名片点赞（就是名片赞）。鑫鑫让你给谁点赞时才调用。

        Args:
            user_id(string): 目标 QQ 号
            times(string): 点赞次数，1-20，默认 10
        '''
        denied = self._tool_guard(event)
        if denied:
            return denied
        if not str(user_id or "").strip().isdigit():
            return "QQ 号不对，得是纯数字。"
        limited = self._limit("card_like")
        if limited:
            return limited
        times = max(1, min(to_int(times, 10), 20))
        try:
            await self._call(event, "send_like", user_id=int(user_id), times=times)
            self._mark_write(event, "card_like")
        except Exception as exc:
            logger.error(f"[qq_toolbox] 名片赞失败: {exc}")
            return "名片赞没点上。用你的口吻说一句等会儿再试，别提技术细节。"
        return f"给 {user_id} 点了 {times} 个名片赞。一句话跟鑫鑫说一声就行。"

    # ---------------- 斜杠指令通道（兜底） -----------------------------

    @filter.command("qq帮助")
    async def cmd_toolbox_help(self, event: AstrMessageEvent):
        yield event.plain_result(HELP_TEXT)

    @filter.command("改头像")
    async def cmd_avatar(self, event: AstrMessageEvent):
        err = self._guard(event)
        if err:
            yield event.plain_result(err)
            return
        source = self._find_image(event)
        if not source:
            yield event.plain_result("用法：发送一张图片时附带「/改头像」指令")
            return
        try:
            await self._call(event, "set_qq_avatar", file=source)
        except Exception as exc:
            logger.error(f"[qq_toolbox] 改头像失败: {exc}")
            yield event.plain_result(f"改头像失败：{exc}")
            return
        yield event.plain_result("头像已更新")

    @filter.command("改昵称")
    async def cmd_nickname(self, event: AstrMessageEvent):
        err = self._guard(event)
        if err:
            yield event.plain_result(err)
            return
        text = self._arg(event, "改昵称")
        if not text:
            yield event.plain_result("用法：/改昵称 你想设置的昵称")
            return
        result = await self._change_nickname(event, text)
        yield event.plain_result(result)

    @filter.command("改签名")
    async def cmd_signature(self, event: AstrMessageEvent):
        err = self._guard(event)
        if err:
            yield event.plain_result(err)
            return
        text = self._arg(event, "改签名")
        if not text:
            yield event.plain_result("用法：/改签名 你想设置的签名")
            return
        result = await self._change_signature(event, text, owner_asked=True, reason="鑫鑫让改")
        yield event.plain_result(result)

    @filter.command("名片赞")
    async def cmd_like_card(self, event: AstrMessageEvent):
        err = self._guard(event)
        if err:
            yield event.plain_result(err)
            return

        target = ""
        for comp in event.get_messages():
            if isinstance(comp, At):
                qq = str(getattr(comp, "qq", "") or "")
                if qq.isdigit():
                    target = qq
                    break

        rest = self._arg(event, "名片赞")
        numbers = [token for token in re.split(r"\s+", rest) if token.isdigit()]
        times = int(self._toolbox_cfg("like_times", 10) or 10)
        if target:
            if numbers:
                times = int(numbers[-1])
        else:
            uids = [num for num in numbers if len(num) >= 5]
            if uids:
                target = uids[0]
            short = [num for num in numbers if len(num) <= 2]
            if short:
                times = int(short[-1])

        if not target:
            yield event.plain_result("用法：/名片赞 @某人 [次数]，或 /名片赞 QQ号 [次数]")
            return

        limited = self._limit("card_like")
        if limited:
            yield event.plain_result(limited)
            return

        times = max(1, min(times, 20))
        try:
            await self._call(event, "send_like", user_id=int(target), times=times)
            self._mark_write(event, "card_like")
        except Exception as exc:
            logger.error(f"[qq_toolbox] 名片赞失败: {exc}")
            yield event.plain_result(f"点赞失败：{exc}")
            return
        yield event.plain_result(f"已给 {target} 名片点赞 {times} 次")

    @filter.command("发说说")
    async def cmd_publish(self, event: AstrMessageEvent):
        err = self._guard(event)
        if err:
            yield event.plain_result(err)
            return
        text = self._arg(event, "发说说")
        images = self._event_images(event)
        if not text:
            yield event.plain_result("用法：/发说说 说说内容（可同时附图片）")
            return
        result = await self._post_feed(event, text, images, speaker="owner")
        yield event.plain_result(result)

    async def _ai_post_cmd(self, event: AstrMessageEvent, cmd: str) -> AsyncGenerator[Any, None]:
        err = self._guard(event)
        if err:
            yield event.plain_result(err)
            return
        result = await self._ai_post(event, self._arg(event, cmd))
        yield event.plain_result(result)

    @filter.command("ai说说")
    async def cmd_ai_post(self, event: AstrMessageEvent):
        async for result in self._ai_post_cmd(event, "ai说说"):
            yield result

    @filter.command("写说说")
    async def cmd_ai_post_alias(self, event: AstrMessageEvent):
        async for result in self._ai_post_cmd(event, "写说说"):
            yield result

    @filter.command("说说列表")
    async def cmd_list(self, event: AstrMessageEvent):
        err = self._guard(event)
        if err:
            yield event.plain_result(err)
            return

        num = int(self._toolbox_cfg("max_list", 10) or 10)
        match = re.search(r"\d+", self._arg(event, "说说列表"))
        if match:
            num = max(1, min(int(match.group()), 20))

        try:
            sess = await self._get_session(event)
            items = await self._msg_list(sess, num, event)
        except Exception as exc:
            logger.error(f"[qq_toolbox] 获取说说列表失败: {exc}")
            yield event.plain_result(f"获取列表失败：{exc}")
            return

        if not items:
            yield event.plain_result("没有取到说说（空间可能未开通或全部私密）")
            return

        self._toolbox_last_list[sess.uin] = items
        yield event.plain_result(self._format_list(items))

    @filter.command("赞说说")
    async def cmd_like_feed(self, event: AstrMessageEvent):
        err = self._guard(event)
        if err:
            yield event.plain_result(err)
            return
        arg = self._arg(event, "赞说说").split()
        target = arg[0] if arg else ""
        limited = self._limit("like")
        if limited:
            yield event.plain_result(limited)
            return
        try:
            sess = await self._get_session(event)
            tid = await self._resolve_feed(event, sess, target)
            await self._like(event, sess, tid)
            self._mark_write(event, "like")
        except Exception as exc:
            logger.error(f"[qq_toolbox] 点赞说说失败: {exc}")
            yield event.plain_result(f"点赞失败：{exc}")
            return
        yield event.plain_result("已点赞")

    async def _comment_flow(self, event: AstrMessageEvent, cmd: str) -> AsyncGenerator[Any, None]:
        err = self._guard(event)
        if err:
            yield event.plain_result(err)
            return
        target, content = self._split_target_content(event, cmd)
        if not content:
            yield event.plain_result(f"用法：/{cmd} [序号] 评论内容")
            return
        limited = self._limit("comment")
        if limited:
            yield event.plain_result(limited)
            return
        try:
            sess = await self._get_session(event)
            tid = await self._resolve_feed(event, sess, target)
            await self._comment(event, sess, tid, content)
            self._mark_write(event, "comment")
            self._refresh_list_cache(sess.uin)
        except Exception as exc:
            logger.error(f"[qq_toolbox] 评论说说失败: {exc}")
            yield event.plain_result(f"评论失败：{exc}")
            return
        yield event.plain_result("评论已发送")

    @filter.command("评说说")
    async def cmd_comment(self, event: AstrMessageEvent):
        async for result in self._comment_flow(event, "评说说"):
            yield result

    @filter.command("评论说说")
    async def cmd_comment_full(self, event: AstrMessageEvent):
        async for result in self._comment_flow(event, "评论说说"):
            yield result

    @filter.command("回复说说")
    async def cmd_comment_reply(self, event: AstrMessageEvent):
        async for result in self._comment_flow(event, "回复说说"):
            yield result

    @filter.command("回复评论")
    async def cmd_reply_comment(self, event: AstrMessageEvent):
        err = self._guard(event)
        if err:
            yield event.plain_result(err)
            return
        rest = self._arg(event, "回复评论")
        parts = rest.split(None, 2)
        if len(parts) < 3:
            yield event.plain_result("用法：/回复评论 <说说序号> <评论序号> <内容>")
            return
        feed, comment, content = parts
        limited = self._limit("comment")
        if limited:
            yield event.plain_result(limited)
            return
        try:
            sess = await self._get_session(event)
            tid, target = await self._resolve_comment(event, sess, feed, comment)
            await self._reply(event, sess, tid, target, content)
            self._mark_write(event, "comment")
            self._refresh_list_cache(sess.uin)
        except Exception as exc:
            logger.error(f"[qq_toolbox] 回复评论失败: {exc}")
            yield event.plain_result(f"回复失败：{exc}")
            return
        yield event.plain_result("回复已发送")

    @filter.command("删说说")
    async def cmd_delete(self, event: AstrMessageEvent):
        err = self._guard(event)
        if err:
            yield event.plain_result(err)
            return
        arg = self._arg(event, "删说说").split()
        if not arg:
            yield event.plain_result("用法：/删说说 序号（先看 /说说列表）")
            return
        limited = self._limit("delete")
        if limited:
            yield event.plain_result(limited)
            return
        try:
            sess = await self._get_session(event)
            tid = await self._resolve_feed(event, sess, arg[0])
            await self._delete(event, sess, tid)
            self._mark_write(event, "delete")
            self._refresh_list_cache(sess.uin)
        except Exception as exc:
            logger.error(f"[qq_toolbox] 删除说说失败: {exc}")
            yield event.plain_result(f"删除失败：{exc}")
            return
        yield event.plain_result("说说已删除")

    # ------------------------------------------------------------------
    # 委派层（2026-12-11）：她自己的手不够用时，把活派出去，挂后台
    #
    # 为什么写在这里而不是单独一个插件：总机 call_tool 的 resolve() 末尾是
    #   return fn if _owned(fn) else None
    # _owned 只认本插件目录里的实现，跨插件一律拒。独立插件哪怕加载成功，
    # 她一喊就是「没有这个工具」。所以委派层必须是本插件的子包。
    # ------------------------------------------------------------------
    _deleg_ready = False

    def _deleg(self):
        """懒加载 shihai_delegation 子包，顺手把后台队列拉起来。"""
        import sys

        root = str(Path(__file__).resolve().parents[1])
        if root not in sys.path:
            sys.path.insert(0, root)
        from shihai_delegation import queue as dq, service as ds

        if not type(self)._deleg_ready:
            try:
                started = dq.start(workers=1)
                logger.info(f"[delegation] 队列启动：{started}")
            except Exception as exc:  # noqa: BLE001 - 队列起不来不该挡住聊天
                logger.warning(f"[delegation] 队列没起来: {exc}")
            type(self)._deleg_ready = True
        return dq, ds

    async def _deleg_ref_image(self, event: AstrMessageEvent) -> list[str]:
        """把这条消息里的图落到 assets/inbox，返回白名单认得的本地路径。

        参考图不能直接拿消息里的 URL 或临时路径去派单：工单只接受
        out/ 与 assets/ 底下的文件，其余一律 ACCESS_DENIED。所以先自己搬进来。
        """
        from shihai_delegation import workorder as wo

        src = (self._find_image(event) or "").strip()
        if not src:
            return []
        if src.startswith("file://"):
            src = unquote(src[7:])

        inbox = wo.home() / "data" / "delegation" / "assets" / "inbox"
        inbox.mkdir(parents=True, exist_ok=True)
        stem = f"{int(time.time())}-{os.urandom(3).hex()}"

        try:
            if src.startswith(("http://", "https://")):
                dst = inbox / (stem + ".img")
                async with aiohttp.ClientSession() as sess:
                    async with sess.get(src, timeout=aiohttp.ClientTimeout(total=60)) as resp:
                        if resp.status != 200:
                            return []
                        dst.write_bytes(await resp.read())
            else:
                p = Path(src)
                if not p.is_file():
                    return []
                dst = inbox / (stem + (p.suffix or ".png"))
                dst.write_bytes(p.read_bytes())
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"[delegation] 参考图落地失败: {exc}")
            return []
        return [str(dst)]

    async def _deleg_send(self, event: AstrMessageEvent, path: str) -> bool:
        """把产物发出去。发不动就返回 False，由调用方改口述路径。"""
        p = Path(path)
        if not p.is_file():
            return False
        try:
            from astrbot.api.message_components import File

            await event.send(event.chain_result([File(name=p.name, file=str(p))]))
            return True
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"[delegation] 产物没发出去（{p.name}）: {exc}")
            return False

    @filter.llm_tool(name="delegate_task")
    async def tool_delegate_task(self, event: AstrMessageEvent, goal: str,
                                 deliver: str = "text", executor: str = "handoff",
                                 via: str = "", output_spec: str = "",
                                 why: str = "", use_this_image: bool = False,
                                 need_review: bool = False):
        '''把一件费时间、或者你这儿根本没有工具的活派出去，挂后台做，不耽误聊天。

        先记牢一件事（2026-12-13 你说「Trae 在你那台电脑上，我够不着它」——那是错的）：
        Trae 和 WorkBuddy 就装在你正在运行的这台 Windows 机器上
        （Trae 在 C:\\Users\\zjx\\AppData\\Local\\Programs\\Trae CN）。
        你跟它们不在两台电脑，就在同一台。派单不需要经过鑫鑫，也不需要等他开机。

        什么时候用：
        - 要写脚本、整理长文、批量改文件 → executor 填 handoff（只落盘等人接）或 trae（直接让 Trae 跑起来）
        - 要生图、改图、拿图做参考 → executor 填 http_image（或 comfy_image）；图就在这条消息里，use_this_image 填 true
        - 要翻唱配音 → executor 填 rvc，use_this_image 一般不填
        - 东西重要、怕一次写歪 → need_review 填 true：先出一稿，再让另一个干活的独立复核，通过才定稿发出去
        什么时候不用：闲聊、叫名字、一句话就能答完的——那些你自己做完更快，别派。

        Args:
            goal(string): 一句话说清要办成什么，越具体越好
            deliver(string): 交付什么，text / file / image / audio
            executor(string): 谁来做，handoff（落盘移交）/ trae（本机 Trae，GUI 自动化真跑）/ http_image / comfy_image / rvc / local / manual
            via(string): 配合 handoff 时说明交给谁，trae 或 workbuddy；留空不填也行
            output_spec(string): 产物要求，例如「写成 result.md，八百字以内」
            why(string): 你为什么派这一单，几个字记下来，用于记账
            use_this_image(bool): 这条消息带着图、且图要当参考图时填 true
            need_review(bool): 要第二个人复核才定稿时填 true（生成与复核串行跑，会慢一倍）
        '''
        denied = self._tool_guard(event)
        if denied:
            logger.info(f"[delegation] 非鑫鑫派单请求：{event.get_sender_id()}")
            return denied

        dq, _ds = self._deleg()
        refs: list[str] = []
        if use_this_image:
            refs = await self._deleg_ref_image(event)
            if not refs:
                return "消息里没找到能用的图。用你的口吻问一句能不能再发一张，别硬派。"

        try:
            if need_review:
                # 两段流水：先出稿，再由另一个执行器独立复核，通过才定稿。
                # 复核不能用 handoff（那只落盘不产出，会一直等到超时＝永远不通过），
                # 所以复核固定走 trae；生成方也顺手避开 handoff。
                maker = executor if executor in ("trae", "http_image", "comfy_image", "rvc") else "trae"
                jid = dq.enqueue("pipeline", dict(
                    goal=goal, deliver=deliver, maker_executor=maker,
                    reviewer_executor="trae", output_spec=output_spec, why=why,
                    ref_images=refs or None))
            else:
                jid = dq.enqueue("dispatch", dict(
                    goal=goal, deliver=deliver, executor=executor, via=via,
                    output_spec=output_spec, why=why, ref_images=refs or None))
        except Exception as exc:  # noqa: BLE001
            logger.error(f"[delegation] 派单失败: {exc}")
            return "这单没派出去。跟鑫鑫说一句等会儿再试，别提后台。"

        who = {"trae": "Trae", "workbuddy": "WorkBuddy"}.get((via or "").strip().lower(), "")
        if need_review:
            tail = "先出一稿，再让另一个人复核，过了才给你。"
        elif executor == "handoff":
            tail = f"交给 {who} 了。" if who else "交给外部去做了。"
        elif executor == "trae":
            tail = "已经让 Trae 开工了，它跑完自动收回。"
        elif executor == "rvc":
            tail = "走本机 RVC，要几分钟。"
        elif executor in ("http_image", "comfy_image"):
            tail = "在画图，出图才算完。"
        else:
            tail = ""
        return (f"派出去了，编号 {jid}。{tail}后台在跑，聊天不受影响。"
                f"这个编号记着：查进度用 check_delegation，派错了要撤用 cancel_delegation；"
                f"现在先跟鑫鑫说一句大概要多久，别提后台、队列和编号。")

    @filter.llm_tool(name="check_delegation")
    async def tool_check_delegation(self, event: AstrMessageEvent, job_id: str):
        '''查一单派出去的活干到哪了。没做完就如实说还在做，别急着说好了。

        Args:
            job_id(string): delegate_task 返回的那个编号
        '''
        dq, _ds = self._deleg()
        try:
            p = dq.progress(job_id)
        except Exception as exc:  # noqa: BLE001
            logger.error(f"[delegation] 查单失败: {exc}")
            return "查不到这一单。跟鑫鑫说一句没找着，别说快了。"
        if not p.get("ok"):
            return "没有这个编号的活。别编，就说没找着。"

        line = p.get("line") or "还在做"
        if p.get("state") != "done":
            return f"{line}。照实跟鑫鑫说，别说快了，也别说还剩几秒。"

        res = p.get("result") or {}
        path = res.get("path") or res.get("dir") or ""
        if path and await self._deleg_send(event, path):
            return "东西已经发出去了。说一句做好了就行，别提文件名和路径。"
        if path:
            return f"做好了，产物在 {path}。直接说做好了，把路径也告诉她。"
        return "这单收尾了，但没留下产物文件。照实说一句。"

    @filter.llm_tool(name="cancel_delegation")
    async def tool_cancel_delegation(self, event: AstrMessageEvent, job_id: str):
        '''撤掉一单还没做完的活。派错了、鑫鑫改主意、或者那单占着后台挡住后面的活时用。

        排队中的直接作废；已经开跑的，会让等待脚本立刻停手、产物不再认领。
        但 Trae 会话里那句指令已经发出去了，撤不回来，它可能还在那儿继续做——
        这一点必须如实说，不许讲成"已经完全停下了"。

        Args:
            job_id(string): 要撤的那一单编号，和 delegate_task 返回的一样
        '''
        denied = self._tool_guard(event)
        if denied:
            return denied
        dq, _ds = self._deleg()
        try:
            r = dq.cancel(job_id)
        except Exception as exc:  # noqa: BLE001
            logger.error(f"[delegation] 撤单失败: {exc}")
            return "没撤成，后台那边出了点问题。照实说一句，别说已经停了。"
        if not r.get("ok"):
            return f"没撤成：{r.get('reason', '原因不明')}。照实说，别编成已经停了。"
        if r.get("was") == "pending":
            return "撤了。这单还没开跑，直接作废，什么都不会发生。"
        return ("撤了。等待脚本已经停手，这一单的产物不会再被认领。"
                "但 Trae 里那句指令已经发出去了、撤不回来，它可能还在做——"
                "跟鑫鑫说清楚这一点，别讲成完全停住了。")

    @filter.llm_tool(name="delegation_selfcheck")
    async def tool_delegation_selfcheck(self, event: AstrMessageEvent):
        '''委派层自检：哪个执行器配好了、今天还剩几张图。只在排查时用，平时别调。'''
        _dq, ds = self._deleg()
        try:
            return json.dumps(ds.selfcheck(), ensure_ascii=False, indent=1)
        except Exception as exc:  # noqa: BLE001
            return f"自检失败：{exc}"
