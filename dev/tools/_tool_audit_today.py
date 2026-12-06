"""按日期聚合工具 schema（只看最近的，避免混入已下线的工具）。"""

import os
import re
import statistics as st
from collections import defaultdict

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
LOG = os.path.join(ROOT, "data", "logs", "astrbot.log")
rx = re.compile(r"tool_top=([^\s]+)")
day = defaultdict(list)

for line in open(LOG, encoding="utf-8", errors="ignore"):
    if "[diag]" not in line:
        continue
    d = line[1:11]
    m = rx.search(line)
    if not m:
        continue
    day[d].append(m.group(1))

for d in sorted(day)[-3:]:
    agg = defaultdict(list)
    for top in day[d]:
        for item in top.split(","):
            if ":" not in item:
                continue
            nm, ln = item.rsplit(":", 1)
            try:
                agg[nm].append(int(ln))
            except ValueError:
                pass
    tot = sum(st.mean(v) for v in agg.values())
    print("== %s：见过 %d 个工具，平均 schema %d 字符 ≈ %.0f token"
          % (d, len(agg), tot, tot * 0.55))
    if d == sorted(day)[-1]:
        for nm, v in sorted(agg.items(), key=lambda kv: -st.mean(kv[1])):
            print("   %-32s %5.0f 字符 ≈ %4.0f token" % (nm, st.mean(v), st.mean(v) * 0.55))
