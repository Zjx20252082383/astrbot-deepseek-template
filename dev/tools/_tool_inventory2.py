"""枚举：模型每轮实际看到的工具清单与描述长度（不打印描述正文）。"""

import glob
import os
import re
import statistics as st
from collections import defaultdict

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
LOG = os.path.join(ROOT, "data", "logs", "astrbot.log")

lens = defaultdict(list)
rx = re.compile(r"tool_top=([^\s]+)")
for line in open(LOG, encoding="utf-8", errors="ignore"):
    m = rx.search(line)
    if not m:
        continue
    for item in m.group(1).split(","):
        if ":" not in item:
            continue
        nm, ln = item.rsplit(":", 1)
        try:
            lens[nm].append(int(ln))
        except ValueError:
            pass

print("== 日志里出现过的工具 %d 个（按描述字符数）" % len(lens))
for nm, l in sorted(lens.items(), key=lambda kv: -st.mean(kv[1]))[:16]:
    print("   %-30s %6.0f 字符 ≈ %4.0f token" % (nm, st.mean(l), st.mean(l) * 0.55))

print("\n== 源码注册点")
owners = defaultdict(list)
for p in glob.glob(os.path.join(ROOT, "data", "plugins", "**", "*.py"), recursive=True):
    if "_retired" in p or ".bak" in os.path.basename(p):
        continue
    txt = open(p, encoding="utf-8", errors="ignore").read()
    for nm in re.findall(r'@filter\.llm_tool\("([^"]+)"\)', txt):
        owners[os.path.basename(os.path.dirname(p))].append(nm)
for k in sorted(owners):
    print("   %-36s %s" % (k, ",".join(sorted(set(owners[k])))))
