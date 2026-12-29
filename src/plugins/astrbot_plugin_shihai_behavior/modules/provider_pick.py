"""后台抖音链路按 id 取 provider；没配、id 拼错或取不到都回落当前会话模型。

DouyinPatrol/DouyinWatch 不继承 SuiteBase，拿不到 self.cfg 和实例方法，
所以做成只依赖 context 的独立函数。任何取模型异常都不能让后台任务崩。
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger("astrbot")

# 已打印过的 (tag, provider_id)，避免每轮刷屏
_LOGGED: set[str] = set()


def pick_provider(context: Any, provider_id: str = "", tag: str = "") -> Any:
    """按配置 id 取 provider，取不到回落会话 provider，都没有则返回 None。

    context 需提供 get_provider_by_id/get_using_provider/provider_manager.inst_map；
    tag 仅用于日志区分是哪条后台链路。
    """
    pid = str(provider_id or "").strip()
    provider = None
    if pid:
        try:
            pm = getattr(context, "provider_manager", None)
            inst_map = getattr(pm, "inst_map", None) if pm is not None else None
            # 先查 inst_map 再调 getter：id 不存在时 getter 会抛 ValueError，
            # 查表把配错降级成一次日志，而不是打死后台循环。
            if isinstance(inst_map, dict) and pid in inst_map:
                getter = getattr(context, "get_provider_by_id", None)
                if callable(getter):
                    provider = getter(pid)
        except Exception as exc:  # noqa: BLE001 - 取模型失败不影响后续回落
            logger.warning("[bg-provider] 按 id 取模型失败（%s）: %s", pid, exc)
    if provider is None:
        try:
            getter = getattr(context, "get_using_provider", None)
            if callable(getter):
                provider = getter()
        except Exception as exc:  # noqa: BLE001
            logger.warning("[bg-provider] 回落会话模型失败: %s", exc)
    _log_once(provider, pid, tag)
    return provider


def _log_once(provider: Any, pid: str, tag: str) -> None:
    """实际命中的模型只打一次；id 拼错静默回落时靠这条日志发现。"""
    key = f"{tag}|{pid}"
    if key in _LOGGED:
        return
    _LOGGED.add(key)
    real = ""
    cfg = getattr(provider, "provider_config", None)
    if isinstance(cfg, dict):
        real = str(cfg.get("id") or "")
    logger.info(
        "[bg-provider] %s 实际模型=%s（配置 %s）",
        tag or "-",
        real or "当前会话模型",
        pid or "<未配置，回落>",
    )


def log_len(tag: str, text: Any) -> int:
    """长度埋点：打一行 ``[bg-len] <tag> chars=<n>`` 并返回字符数。

    某条链路正文突然塌到个位数通常是模型偷懒，账单上看不出来，只能靠长度分布发现。
    统计：grep "[bg-len]" log | python tools/_bg_len_probe.py
    """
    s = str(text or "")
    n = len(s)
    try:
        logger.info("[bg-len] %s chars=%d", tag, n)
    except Exception:  # noqa: BLE001 - 埋点不能影响主流程
        pass
    return n
