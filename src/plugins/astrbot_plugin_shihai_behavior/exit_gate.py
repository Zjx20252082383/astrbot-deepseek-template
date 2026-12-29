"""所有对外文本和工具结果的统一出口闸。

模型回复、语音、主动消息和落库历史走 gate_text/gate_block；工具返回进上下文前
走 gate_tool_result。括号剥离与 sanitize.py 同一套规则；JSON 和代码块不处理。
"""

from __future__ import annotations

import re
from typing import Any

try:                                     # 插件内相对导入
    from .sanitize import sanitize_meta_lines
except ImportError:                      # 离线脚本直连同目录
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
    """出口闸主函数：去 think 块、时间锚、元指令回声行和括号独白。"""
    if not text:
        return ""
    t = str(text)
    t = _THINK.sub("", t)
    t = _THINK_LINE.sub("", t)
    t = t.replace("[Conversa主动发起对话]", "")
    t = sanitize_meta_lines(t)
    kept = []
    for line in t.splitlines():
        s = line.strip()
        if s and (_META_ECHO_LINE.match(s) or s.startswith(_META_LINE_PREFIXES)):
            continue
        kept.append(line)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(kept)).strip()


def gate_block(block: Any) -> Any:
    """就地净化 str 或 dict 消息块，返回原对象。"""
    if isinstance(block, str):
        return gate_text(block)
    if isinstance(block, dict):
        for key in ("content", "text"):
            if isinstance(block.get(key), str):
                block[key] = gate_text(block[key])
    return block


def gate_tool_result(tool_result: Any) -> int:
    """净化工具返回里的文本片段，返回改动数；JSON/数组等结构化结果整段跳过。"""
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
