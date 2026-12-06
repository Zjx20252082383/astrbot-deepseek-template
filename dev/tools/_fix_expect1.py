# -*- coding: utf-8 -*-
"""把第一批自测里过时的期望值同步到第二批的措辞（2026-11-21）。

1) _mem_abs_day：第二批把"今天→11-20"改成"今天→当天"，避免与行首日期撞车；
2) system 文案：第二批把"【时间】你收到的历史消息"改成"【时间】每条消息开头的〔"。
幂等，重跑无副作用。
"""
from pathlib import Path

P = Path(r"E:\Users\zjx\Desktop\deepseek接QQ小号\tools\_test_time_aware.py")
s = P.read_text(encoding="utf-8")
pairs = [
    ('"11-20 被捉了一回"', '"当天被捉了一回"'),
    ('"11-20晚刷了会抖音"', '"当晚刷了会抖音"'),
    ('"11-20早起来就喊我小满"', '"当天早上起来就喊我小满"'),
    ('"11-19 那事翻篇了"', '"前一天那事翻篇了"'),
    ('"11-20 还在说马原课"', '"那时还在说马原课"'),
    ('"11-18 他值班"', '"前两天他值班"'),
    ('"【时间】你收到的历史消息"', '"【时间】每条消息开头的〔"'),
]
n = 0
for a, b in pairs:
    if a in s:
        s = s.replace(a, b)
        n += 1
P.write_text(s, encoding="utf-8")
print(f"replaced {n}/{len(pairs)}")
