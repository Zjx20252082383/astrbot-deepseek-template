# -*- coding: utf-8 -*-
"""看 11-19 15:40-16:00 与 11-20 08:50-09:05 那几笔固定 0.0989 元到底在干什么。"""
import pathlib
import re

LOG = pathlib.Path(r"E:\Users\zjx\Desktop\deepseek接QQ小号\data\logs\astrbot.log")
lines = LOG.read_text(encoding="utf-8", errors="replace").splitlines()

WINDOWS = [("2026-11-19 15:44", "2026-11-19 16:00"),
           ("2026-11-20 08:50", "2026-11-20 09:05")]

KEY = re.compile(r"cache-diag|Agent 使用工具|qq\(aiocqhttp\)|晨间|简报|diary|日记|巡逻|patrol|"
                 r"toolrag|工具裁剪|定时|cron|diag\] ts=")

for a, b in WINDOWS:
    print("\n" + "=" * 20, a, "→", b, "=" * 20)
    for ln in lines:
        ts = ln[1:20]
        if not (a <= ts <= b):
            continue
        if not KEY.search(ln):
            continue
        s = ln[22:]
        s = re.sub(r"\[Core\] \[INFO\] \[", "[", s)
        print("  " + ts + "  " + s[:170])

