"""通道登记：谁从哪个端口说话，主动开口该发回哪。

背景（2026-12-09）：主动消息的目标写死在
`ProactiveSender.target = f"{platform_id}:FriendMessage:{owner_qid}"`，
而 `platform_id` 读配置、默认 "qq"。于是一个结构性问题——
不管鑫鑫是从网页、QQ 还是别的地方来，她的主动消息只会往 QQ 发；
换个入口，她就"看不见"这个人，回话也只能回 QQ 那边。

做法：把每个平台**最近一次真实会话**的 `unified_msg_origin` 记下来，
主动开口时按 `primary_channel` 优先级挑一个能到的，挑不到才退回静态目标。

写入：`record(event)` —— 由 `inject_intent` 在每条进来的消息上调一次。
读取：`primary_target()` —— 由 `ProactiveSender.target` 通过
      `target_resolver` 回调取用。
留痕：`source_line(event)` —— 告诉模型"这条是从哪个端口来的"，别再默认是 QQ。
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

# 平台名 → 人话。写在提示词里的是人话，不是 webchat / aiocqhttp 这种内部代号。
LABELS: dict[str, str] = {
    "webchat": "网页聊天",
    "aiocqhttp": "QQ 私聊",
    "qqofficial": "QQ 官方机器人",
    "qqofficial_webhook": "QQ 官方机器人",
    "douyin": "抖音",
    "telegram": "Telegram",
    "lark": "飞书",
    "dingtalk": "钉钉",
    "wecom": "企业微信",
}

# 这些平台背后是真实 QQ 号，得认人；网页那边只有本人在用，不必卡 sender。
OWNER_ONLY = {"aiocqhttp", "qqofficial", "qqofficial_webhook", "douyin"}

# 主通道没记录、但其他通道有记录时的兜底顺序（越靠前越优先）
FALLBACK_ORDER = ["webchat", "aiocqhttp", "qqofficial", "qqofficial_webhook"]


class ChannelRegistry:
    def __init__(self, path: str | Path, primary: str = "webchat",
                 owner_qid: str = "") -> None:
        self.path = Path(path)
        self.primary = (primary or "webchat").strip()
        self.owner_qid = str(owner_qid or "")
        self._data: dict[str, dict[str, Any]] = self._load()

    # ---------- 落盘 ----------
    def _load(self) -> dict[str, dict[str, Any]]:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                return {str(k): v for k, v in raw.items() if isinstance(v, dict)}
        except Exception:
            return {}
        return {}

    def _save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = str(self.path) + ".tmp"
            Path(tmp).write_text(
                json.dumps(self._data, ensure_ascii=False, indent=2),
                encoding="utf-8")
            os.replace(tmp, str(self.path))
        except Exception:
            # 登记失败不该拖垮对话：最坏结果只是主动消息走了旧目标。
            pass

    # ---------- 写入 ----------
    def record(self, event: Any) -> str:
        """记下这条消息的来处；返回人话标签（`记录失败` 时返回空串）。"""
        try:
            umo = str(getattr(event, "unified_msg_origin", "") or "").strip()
            if not umo:
                return ""
            platform = str(getattr(event, "get_platform_name", lambda: "")() or "").strip()
            if not platform:
                platform = umo.split(":", 1)[0]
            sender = str(getattr(event, "get_sender_id", lambda: "")() or "").strip()
            if platform in OWNER_ONLY and self.owner_qid and sender != self.owner_qid:
                return ""   # 别人（或别的号）的消息不能顶掉本人的通道
            prev = self._data.get(platform) or {}
            # 同一个会话重复进来就不写盘，省 IO：umo 没变、10 分钟内都算同一次
            if (prev.get("umo") == umo and int(time.time()) - int(prev.get("ts", 0)) < 600):
                prev["ts"] = int(time.time())
                return self.label(platform)
            self._data[platform] = {
                "umo": umo,
                "sender": sender,
                "ts": int(time.time()),
            }
            self._save()
            return self.label(platform)
        except Exception:
            return ""

    # ---------- 读取 ----------
    def label(self, platform: str) -> str:
        return LABELS.get(platform, platform or "未知通道")

    def platform_of(self, event: Any) -> str:
        try:
            platform = str(getattr(event, "get_platform_name", lambda: "")() or "").strip()
            if platform:
                return platform
            umo = str(getattr(event, "unified_msg_origin", "") or "")
            return umo.split(":", 1)[0]
        except Exception:
            return ""

    def source_line(self, event: Any) -> str:
        """给模型的一句"你这条从哪来"，避免她一律按 QQ 私聊的语境回话。"""
        platform = self.platform_of(event)
        if not platform:
            return ""
        name = self.label(platform)
        if platform in OWNER_ONLY:
            return (f"【从哪来】这条是「{name}」进来的，回话直接回到这个通道；"
                    f"不要假设对方在用 QQ。")
        return (f"【从哪来】这条是「{name}」进来的（不是 QQ），"
                f"回话直接回到这个通道；对方此刻在屏幕前看网页。")

    def primary_target(self) -> str:
        """主动开口该发哪：主通道优先，其次按兜底顺序，最后任意有记录的。"""
        try:
            order = [self.primary] + [p for p in FALLBACK_ORDER if p != self.primary]
            for platform in order:
                item = self._data.get(platform) or {}
                umo = str(item.get("umo") or "").strip()
                if umo:
                    return umo
            # 都不在名单里（比如某种新入口）：挑最近说话的那个
            latest = max(self._data.items(), key=lambda kv: int(kv[1].get("ts", 0) or 0),
                         default=(None, {}))
            umo = str((latest[1] or {}).get("umo") or "").strip()
            return umo
        except Exception:
            return ""

    def snapshot(self) -> dict[str, dict[str, Any]]:
        return {p: dict(v) for p, v in self._data.items()}
