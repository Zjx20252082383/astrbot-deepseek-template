"""后台任务的 provider 选择（2026-11-20）。

为什么单独一个模块，而不是挂在 SuiteBase 上：
    抖音的两个后台类 ``DouyinPatrol`` / ``DouyinWatch`` 是**独立类**，不继承
    ``ToolboxSuiteBase``，所以既拿不到 ``self.cfg``，也调不到 SuiteBase 上的
    辅助方法。2026-11-20 曾在 base.py 加过 ``bg_provider()`` 并接到这两个类上，
    直接 AttributeError，已回退。把"按 id 取 provider、取不到就回落"抽成不依赖
    任何实例状态的纯函数，独立类只要持有 ``context`` 就能用。

语义：
    - ``provider_id`` 为空 → 等于不启用，直接用会话 provider（旧行为，零风险）；
    - 配了 id 但 inst_map 里没有（id 拼错、provider 未注册）→ 回落会话 provider
      并打一次日志。**不允许因为配错而让后台任务崩掉。**

AstrBot 侧的对应机制（已核对）：
    - ``core/provider/manager.py:585``：``self.inst_map[provider_config["id"]] = inst``
      —— inst_map 的 key 就是配置里手写的 ``id`` 字段，不会被 ``{source}/{model}``
      重算覆盖；
    - ``core/provider/sources/openai_source.py:113-116``：每个 provider 读自己的
      ``custom_extra_body`` 并合并进 ``extra_body`` —— 所以"同一个 model、不同
      provider"可以分别开/关思考，互不影响。
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger("astrbot")

# 已打印过的 (tag, provider_id) 组合，避免每轮刷屏
_LOGGED: set[str] = set()


def pick_provider(context: Any, provider_id: str = "", tag: str = "") -> Any:
    """按 provider_id 取 provider；取不到就回落当前会话 provider。

    Args:
        context: AstrBot 的 Star 上下文，需有 ``get_provider_by_id`` /
            ``get_using_provider`` / ``provider_manager.inst_map``。
        provider_id: 目标 provider 的 id（配置里的 ``id`` 字段）。空 = 不启用。
        tag: 日志前缀，用来分辨是哪条后台链路取的。

    Returns:
        provider 实例；完全取不到时返回 None（调用方照旧判空）。
    """
    pid = str(provider_id or "").strip()
    provider = None
    if pid:
        try:
            pm = getattr(context, "provider_manager", None)
            inst_map = getattr(pm, "inst_map", None) if pm is not None else None
            # 先查 inst_map 再调 getter：getter 在 id 不存在时会抛 ValueError，
            # 预先查表可以把"配错"降级成一次日志，而不是把后台循环打死。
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
    """把"实际用了哪个模型"打一次——配了 id 却拼错时会静默回落，不打就看不出来。"""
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
    """打一行输出长度埋点，返回字符数。

    为什么要这个（鑫鑫 2026-11-20 定）：关掉深度思考后，成本主要省在 reasoning
    那 81% 上，正文本身该差不多长。如果某条链路的正文突然塌到个位数，那才是
    "模型偷懒"的证据 —— 这种退化在账单上看不出来，只能靠长度分布发现。

    统一格式 ``[bg-len] <tag> chars=<n>``，一行一条，方便 grep 统计：
        grep "[bg-len]" log | python tools/_bg_len_probe.py
    """
    s = str(text or "")
    n = len(s)
    try:
        logger.info("[bg-len] %s chars=%d", tag, n)
    except Exception:  # noqa: BLE001 - 埋点不能影响主流程
        pass
    return n
