"""按字面关键词判断这一轮要不要注入时间线片段。

不读记忆、不参与排序。「后来」「一开始」这类是叙事连接词，日常误触发高，不收。
"""

from __future__ import annotations

# 时间指示词：明确指向过去某一天或某一段
_TIME_WORDS: tuple[str, ...] = (
    "昨天", "前天", "上周", "上个月", "前几",
    "那天", "哪天", "上次", "那次", "上回",
    "之前", "那会儿", "当时", "什么时候", "几号",
)

# 记忆动词：明确在要求回忆
_RECALL_VERBS: tuple[str, ...] = (
    "还记得", "记得吗", "想起", "提过", "说过",
)

RECALL_KEYWORDS: tuple[str, ...] = _TIME_WORDS + _RECALL_VERBS


def needs_timeline(query: str) -> bool:
    # 空 query 是纯图片/语音，该说眼前的东西，不灌时间线
    q = str(query or "").strip()
    if not q:
        return False
    return any(kw in q for kw in RECALL_KEYWORDS)
