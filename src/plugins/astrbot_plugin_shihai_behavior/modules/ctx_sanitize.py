# -*- coding: utf-8 -*-
"""上下文洗涤：把历史里"发了也没用"的部分压掉，其余一个字不动。

实测依据（data_v4.db 最近一段会话，54 条 5,123 字符）：
  · 4 条 tool 消息里，1 条长返回就占 1,838 字符（网页抓取/榜单这类 JSON）；
  · assistant 的 content 是 [{type, think, encrypted}]，think 段 125~211 字符，
    是上一轮的推理草稿，下一轮再带一遍不会让她更聪明。

三条原则：
  1. 只改内容长度，不改 role / tool_call_id 等结构字段（改了会伤 tool 协议）；
  2. 省略要"一次性"：同一条消息一旦被压成占位符，后续轮次就一直是一模一样的
     字符串，不会再变——否则每轮换长度等于每轮把缓存打碎；
  3. 最后一条（当前用户消息）永远不碰。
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
    """就地洗涤 contexts，返回 (contexts, 统计)。

    keep_tool: 最近几条工具返回保留原文（更早的压成占位符）
    tool_chars: 保留的那几条超过这个长度就截断
    think_chars: assistant 里 think 段保留多少字符；0 = 整段压成占位符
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
        # 幂等：已经洗过的（整条占位 / 尾巴带截断标记）不再动。
        # 否则第二轮会把「300 字 + 提示语」再截一次，长度每轮变一点，缓存就永远命中不了。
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
