"""统一出口闸（设计报告第 10 章）——全插件唯一收口点。

为什么必须只有一个：2026-11-21 核查发现净化逻辑存在两份实现
（dafeiyu_core.py:194 与 sanitize.py:67），规则各写一半，改一处漏一处。
现在所有出口都调这里：

  1) 模型回复 / 语音 TTS / 主动消息  → gate_text
  2) 写回上下文与落库的历史行        → gate_text / gate_block
  3) 工具返回值（进上下文前）        → gate_tool_result

纪律：
  · 只剥「像独白的括号」，正文里成对、短、含中文的补充说明也会被剥 —— 与
    sanitize.py 的判定一致，不另立标准。
  · 工具返回的 JSON / 代码块不动（避免把结构化数据改坏）。
"""

from __future__ import annotations

import re
from typing import Any

try:                                     # 插件内（相对导入）
    from .sanitize import sanitize_meta_lines
except ImportError:                      # 离线脚本直连（同目录）
    from sanitize import sanitize_meta_lines

_THINK = re.compile(r"<think>.*?</think>", re.S | re.I)
_THINK_LINE = re.compile(r"^\s*</?think>\s*$", re.I | re.M)
_META_ECHO_LINE = re.compile(
    r"(?i)^\s*(user\s*)?converser\s*[，,：:]?\s*(主动发起)?对话\s*[。.．]?\s*$"
)
_META_LINE_PREFIXES = (
    "补充说明", "【热榜分享规矩】", "【身份锚点】", "【工具纪律】",
    "【重要·工具纪律】", "【插件铁律】", "【绝对禁止】", "【回复速度铁律】",
    "【语音表达规范】",
)
_JSONISH = re.compile(r"^\s*[\{\[]")


def gate_text(text: Any) -> str:
    """出口闸主函数：时间锚 + think 块 + 元指令回声行 + 括号独白。"""
    if not text:
        return ""
    t = str(text)
    t = _THINK.sub("", t)
    t = _THINK_LINE.sub("", t)
    t = t.replace("[Conversa主动发起对话]", "")
    t = sanitize_meta_lines(t)          # 单一时限源：sanitize.py
    kept = []
    for line in t.splitlines():
        s = line.strip()
        if s and (_META_ECHO_LINE.match(s) or s.startswith(_META_LINE_PREFIXES)):
            continue
        kept.append(line)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(kept)).strip()


def gate_block(block: Any) -> Any:
    """上下文里的消息块（dict / str）就地净化，返回同一形状。"""
    if isinstance(block, str):
        return gate_text(block)
    if isinstance(block, dict):
        for key in ("content", "text"):
            if isinstance(block.get(key), str):
                block[key] = gate_text(block[key])
    return block


def gate_tool_result(tool_result: Any) -> int:
    """工具返回值进上下文前净化；返回被改动的片段数。

    CallToolResult.content 是一串 TextContent / ImageContent：
      · 有 .text 的才处理；
      · 看起来像 JSON / 数组的整段跳过（结构化结果不能剥括号）。
    """
    if tool_result is None:
        return 0
    items = getattr(tool_result, "content", None)
    if not items:
        return 0
    changed = 0
    for item in items:
        raw = getattr(item, "text", None)
        if not isinstance(raw, str) or not raw.strip():
            continue
        if _JSONISH.match(raw):
            continue
        clean = gate_text(raw)
        if clean != raw and clean:
            try:
                item.text = clean
                changed += 1
            except Exception:  # noqa: BLE001 - pydantic 冻结时退回拷贝
                pass
    return changed
