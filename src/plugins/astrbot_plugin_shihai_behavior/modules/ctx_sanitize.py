# -*- coding: utf-8 -*-
"""压缩历史里没用的长工具返回和 think 段，其余字段不动。

只改 content 长度，不碰 role/tool_call_id 等结构；压缩必须幂等，同一条之后
保持同一占位串，否则每轮长度变化会打碎前缀缓存；最后一条用户消息不处理。
"""
from __future__ import annotations

from typing import Any

PLACEHOLDER = "[这条工具返回较早，内容已省略]"
THINK_PLACEHOLDER = "[推理已省略]"


def _is_tool(msg: dict) -> bool:
    return str(msg.get("role") or "") == "tool"


def _tool_text(msg: dict) -> str:
    c = msg.get("content")
    return c if isinstance(c, str) else ""


def sanitize(contexts: list[dict], keep_tool: int = 3, tool_chars: int = 300,
             think_chars: int = 0) -> tuple[list[dict], dict]:
    """就地洗涤 contexts，返回 (contexts, stats)。

    最近 keep_tool 条工具返回保留原文，更早的压成占位；保留条超过 tool_chars 就截断；
    think_chars 是 think 段保留字符数，0 表示整段压掉。
    """
    stats = {"tool_total": 0, "tool_cut": 0, "tool_trunc": 0,
             "think_total": 0, "think_cut": 0, "saved": 0,
             "tool_saved": 0, "think_saved": 0}
    if not contexts:
        return contexts, stats

    # 最后一条不碰（正在回答的那句）
    limit = max(0, len(contexts) - 1)

    tool_idx = [i for i in range(limit) if _is_tool(contexts[i])]
    stats["tool_total"] = len(tool_idx)
    keep = set(tool_idx[-keep_tool:]) if keep_tool > 0 else set()

    for i in tool_idx:
        txt = _tool_text(contexts[i])
        if not txt:
            continue
        # 幂等：已占位或已带截断尾巴的不再处理，否则每轮重截、长度漂移，缓存无法命中。
        if txt == PLACEHOLDER or txt.endswith("字）"):
            continue
        if i not in keep:
            cut_chars = max(0, len(txt) - len(PLACEHOLDER))
            stats["saved"] += cut_chars
            stats["tool_saved"] += cut_chars
            contexts[i] = {**contexts[i], "content": PLACEHOLDER}
            stats["tool_cut"] += 1
        elif len(txt) > tool_chars:
            cut = txt[:tool_chars] + "…（已截断 %d 字）" % (len(txt) - tool_chars)
            stats["saved"] += len(txt) - len(cut)
            stats["tool_saved"] += len(txt) - len(cut)
            contexts[i] = {**contexts[i], "content": cut}
            stats["tool_trunc"] += 1

    for i in range(limit):
        if str(contexts[i].get("role") or "") != "assistant":
            continue
        blocks = contexts[i].get("content")
        if not isinstance(blocks, list):
            continue
        changed = False
        new_blocks = []
        for b in blocks:
            if isinstance(b, dict) and isinstance(b.get("think"), str) and b["think"]:
                stats["think_total"] += 1
                old = b["think"]
                if len(old) > think_chars:
                    new = old[:think_chars] + THINK_PLACEHOLDER if think_chars else THINK_PLACEHOLDER
                    stats["saved"] += len(old) - len(new)
                    stats["think_saved"] += len(old) - len(new)
                    b = {**b, "think": new}
                    changed = True
                    stats["think_cut"] += 1
            new_blocks.append(b)
        if changed:
            contexts[i] = {**contexts[i], "content": new_blocks}

    return contexts, stats


def describe(stats: dict) -> str:
    return ("[ctx-clean] 工具 %d 条（省略 %d、截断 %d，省 %d 字），think %d 段（压掉 %d，省 %d 字），"
            "合计省 %d 字符" % (stats.get("tool_total", 0), stats.get("tool_cut", 0),
                             stats.get("tool_trunc", 0), stats.get("tool_saved", 0),
                             stats.get("think_total", 0), stats.get("think_cut", 0),
                             stats.get("think_saved", 0), stats.get("saved", 0)))
