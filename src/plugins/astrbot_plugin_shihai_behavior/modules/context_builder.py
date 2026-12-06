# -*- coding: utf-8 -*-
"""上下文拼接模块（§10 状态机解耦）。

从 main.py 拆出来的纯函数：
- _persona_block：人格设定块
- _decision_block：决策状态块
- _group_recent_block：群聊近期消息块

拆出来后：
1. main.py 变薄，只负责事件路由和状态管理
2. 拼接逻辑可以独立测试
3. 改 prompt 不用动 main.py
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional


def build_persona_block(persona: str, system_prompt: str = "") -> str:
    """人格设定块：把人格描述和系统提示拼成人设行。"""
    parts = []
    if persona:
        parts.append(persona.strip())
    if system_prompt:
        parts.append(system_prompt.strip())
    return "\n".join(parts)


def build_decision_block(state: Dict[str, Any]) -> str:
    """决策状态块：把当前状态（情绪、念头、关系）拼成一行提示。

    给模型看的：她现在是什么状态，不是"该怎么说"。
    """
    lines = []
    # 情绪
    e_dom = state.get("e_dom", "")
    e_dom_value = state.get("e_dom_value", 0.0)
    if e_dom:
        lines.append(f"当前情绪：{e_dom}（强度 {e_dom_value:.2f}）")
    # 念头
    u = state.get("u", 0.0)
    if u > 0.5:
        lines.append(f"内心念头强度：{u:.2f}")
    # 关系
    g_relation = state.get("goals", {}).get("g_relation", 0.0)
    if g_relation > 0:
        lines.append(f"关系亲密度：{g_relation:.2f}")
    return "\n".join(lines)


def build_group_recent_block(rows: List[Dict[str, Any]], max_rows: int = 5) -> str:
    """群聊近期消息块：把最近几条群聊消息拼成上下文。

    rows: [{"nickname": "...", "text": "...", "ts": ...}, ...]
    """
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
    """记忆块：把检索到的事实和事件拼成提示词。

    facts: FactItem 列表
    events: EventItem 列表
    """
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
