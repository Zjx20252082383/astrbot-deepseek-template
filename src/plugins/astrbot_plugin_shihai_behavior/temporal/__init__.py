# -*- coding: utf-8 -*-
"""Temporal Core（时间语义层）—— 识海行为插件的时间底座。

对外只暴露三样东西：
    Interval   区间（epoch 秒 + 精度）
    resolve    唯一的中文时间解析器
    render_human / status_label  给模型看的绝对文本与状态结论

设计文档：docs/TEMPORAL_ARCH.md
"""
from .interval import (  # noqa: F401
    ALLEN, INVERSE, PRECISIONS, Interval, coarsest, interval_constraints,
    stp_inconsistent,
)
from .resolver import (  # noqa: F401
    CST, Resolution, cn2int, render_human, resolve, resolve_all, status_label,
)
