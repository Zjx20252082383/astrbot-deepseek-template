# -*- coding: utf-8 -*-
"""拼 prompt 里的人格、状态、群消息和记忆块，都是纯函数。"""
from __future__ import annotations

from typing import Any, Dict, List, Optional


def build_persona_block(persona: str, system_prompt: str = "") -> str:
    parts = []
    if persona:
        parts.append(persona.strip())
    if system_prompt:
        parts.append(system_prompt.strip())
    return "\n".join(parts)


def build_decision_block(state: Dict[str, Any]) -> str:
    # 只摆她现在的状态，不写该怎么说
    lines = []
    e_dom = state.get("e_dom", "")
    e_dom_value = state.get("e_dom_value", 0.0)
    if e_dom:
        lines.append(f"当前情绪：{e_dom}（强度 {e_dom_value:.2f}）")

    u = state.get("u", 0.0)
    if u > 0.5:
        lines.append(f"内心念头强度：{u:.2f}")

    g_relation = state.get("goals", {}).get("g_relation", 0.0)
    if g_relation > 0:
        lines.append(f"关系亲密度：{g_relation:.2f}")
    return "\n".join(lines)


def build_group_recent_block(rows: List[Dict[str, Any]], max_rows: int = 5) -> str:
    if not rows:
        return ""
    lines = ["【群里最近在聊】"]
    for r in rows[:max_rows]:
        nick = r.get("nickname", "某人")
        text = r.get("text", "").strip()
        if text:
            lines.append(f"  {nick}：{text[:50]}")
    return "\n".join(lines)


def build_memory_block(facts: List[Any], events: List[Any]) -> str:
    lines = []
    if facts:
        lines.append("【你记得的事】")
        for f in facts:
            prefix = ""
            if getattr(f, "perspective", "self") == "other":
                prefix = "[他人的事] "
            lines.append(f"  {prefix}{f.subject} {f.predicate} {f.obj}")
    if events:
        lines.append("【最近的事】")
        for ev in events:
            lines.append(f"  {ev.content[:80]}")
    return "\n".join(lines)
