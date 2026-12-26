# -*- coding: utf-8 -*-
"""11-19 / 11-20 两天日志里的调用与活动盘点。
"""
import pathlib
import re
from collections import Counter, defaultdict

LOG = pathlib.Path(r"E:\Users\zjx\Desktop\deepseek接QQ小号\data\logs\astrbot.log")
text = LOG.read_text(encoding="utf-8", errors="replace")
lines = text.splitlines()

days = ("2026-11-19", "2026-11-20")
sel = [ln for ln in lines if any(d in ln[:24] for d in days)]
print("两天总行数:", len(sel))

pat_head = re.compile(r"^\[(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)\]")
kinds = Counter()
diag = []
tools = []
msgs = []
for ln in sel:
    m = pat_head.match(ln)
    if not m:
        continue
    ts = m.group(1)
    if "[diag]" in ln:
        diag.append(ts)
    if "Agent 使用工具" in ln:
        tm = re.search(r"Agent 使用工具: (\[.*?\])", ln)
        tools.append((ts, tm.group(1) if tm else "?"))
    if "[qq(aiocqhttp)]" in ln and ":" in ln:
        msgs.append((ts, ln.split("]", 2)[-1][:60]))

print("diag(≈LLM请求) 条数:", len(diag))
print("工具调用条数:", len(tools))
print("QQ消息事件条数:", len(msgs))

print("\n按天 diag:")
for d in days:
    print(" ", d, sum(1 for t in diag if t.startswith(d)))

print("\n工具调用排行:")
for name, n in Counter(tools).most_common(0):
    pass
cnt = Counter()
for ts, lst in tools:
    for name in re.findall(r"'([^']+)'", lst):
        cnt[name] += 1
for k, v in cnt.most_common(20):
    print(f"  {v:4d}  {k}")

print("\n日志里其它高频模块(两天, top15):")
mod = Counter()
for ln in sel:
    m = re.search(r"\] \[INFO\] \[([^\]]+)\]", ln)
    if m:
        mod[m.group(1)] += 1
for k, v in mod.most_common(15):
    print(f"  {v:5d}  {k}")

print("\n15:40-16:00 片段(前 25 行):")
for ln in sel:
    if "2026-11-19 15:4" in ln[:24] or "2026-11-19 15:5" in ln[:24]:
        print("   ", ln[:150])
        if ln[:24] > "2026-11-19 16:00":
            break
