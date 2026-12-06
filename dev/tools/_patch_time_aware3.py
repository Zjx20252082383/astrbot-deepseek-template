# -*- coding: utf-8 -*-
"""第三批：补"无时间标记的历史怎么读"（2026-11-21）。

为什么还要这一条：重启前的历史是在旧版本里写的，那些消息既没带〔〕、
注入的"（现在是 …）"也已经被 _TIME_INJECT_RE 剥干净 —— 重启后它们
仍然是**无戳**的。如果不说清楚，她只会把最近几条有戳的当成全部时间线，
把前面一大段无戳的旧话按"刚刚"读，等于老毛病换个位置复发。

改法：在【时间】节末尾加一句——没有〔〕的是更早说过、具体时刻已记不清的话，
别当成刚发生，也别给它编当下场景。一句常量，不改结构、不碰历史。
"""
from __future__ import annotations

import shutil
import sys
import time
from pathlib import Path

MAIN = Path(r"E:\Users\zjx\Desktop\deepseek接QQ小号\data\plugins\astrbot_plugin_shihai_behavior\main.py")
STAMP = time.strftime("_bak_timeaware3_%Y%m%d_%H%M%S")

OLD = '''                                   "他追问一句就发现时间对不上，说明你第一眼没看时间。"
                                   "拿不准隔了多久，就按〔〕里的时间算，别自己改口。")'''

NEW = '''                                   "他追问一句就发现时间对不上，说明你第一眼没看时间。"
                                   "没有〔〕标记的消息，是你更早说过的话、"
                                   "具体是几点已经记不清了——别把它当成刚刚才发生，"
                                   "也别替它编一个当下的场景。"
                                   "拿不准隔了多久，就按〔〕里的时间算，别自己改口。")'''


def main() -> int:
    if not MAIN.exists():
        print(f"[fail] 文件不存在: {MAIN}")
        return 1
    bak = MAIN.with_name(MAIN.name + STAMP)
    if not bak.exists():
        shutil.copy2(MAIN, bak)
        print(f"[bak ] main.py -> {bak.name}")
    src = MAIN.read_text(encoding="utf-8")
    if NEW in src:
        print("[skip] 已改过")
        return 0
    if OLD not in src:
        print("[fail] 找不到【时间】节末尾，未替换")
        return 1
    MAIN.write_text(src.replace(OLD, NEW, 1), encoding="utf-8")
    print("[ok  ] main.py: 【时间】补无标记消息口径")
    return 0


if __name__ == "__main__":
    sys.exit(main())
