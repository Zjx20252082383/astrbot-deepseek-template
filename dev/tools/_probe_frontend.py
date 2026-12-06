# -*- coding: utf-8 -*-
"""2026-11-21 前端卡顿体检（只读静态统计）。"""
import re
from pathlib import Path

FE = Path(r"E:\Users\zjx\Desktop\deepseek接QQ小号\front_end")
KEYS = ["requestAnimationFrame", "setInterval", "setTimeout", "touchmove",
        "preventDefault", "forceSimulation", "getContext('2d'", "WebGL",
        "innerHTML", "appendChild", "filter(", "JSON.parse", "fetch(",
        "will-change", "box-shadow", "backdrop-filter", "blur("]

for name in ("记忆星云.html", "识海心智观测台.html", "index.html", "chat.html"):
    p = FE / name
    if not p.exists():
        continue
    s = p.read_text(encoding="utf-8", errors="ignore")
    print(f"===== {name}  {len(s):,} 字符 ====")
    for k in KEYS:
        c = s.count(k)
        if c:
            print(f"  {k:<28} x{c}")
    # 大循环线索
    for pat in (r"for\s*\([^)]*nodes", r"nodes\.forEach", r"d3\.forceSimulation"):
        m = len(re.findall(pat, s))
        if m:
            print(f"  <regex {pat}> x{m}")
