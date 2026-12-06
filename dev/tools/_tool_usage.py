# -*- coding: utf-8 -*-
"""从 astrbot.log 统计：每个工具的**真实调用次数**、LLM 请求次数、续轮次数。

用途：给"哪些工具可以下架"一个实际依据（保留集出现率 ≠ 真被调用）。
"""
import re, os, sys
from collections import Counter

LOG = sys.argv[1] if len(sys.argv) > 1 else r"E:\Users\zjx\Desktop\deepseek接QQ小号\data\logs\astrbot.log"

TOOL = re.compile(r"使用工具：([A-Za-z0-9_\-]+)，参数")
DIAG = re.compile(r"\[cache-diag\]")
LLMREQ = re.compile(r"\[llm\]|provider.*request|\[p1\] 工具常驻")
DATC = re.compile(r"^\[(\d{4}-\d{2}-\d{2}) (\d{2}):(\d{2}):(\d{2})\]")

calls = Counter()
days = Counter()
diag = 0
agent_tool_lines = 0
lines = 0

with open(LOG, encoding="utf-8", errors="replace") as f:
    for line in f:
        lines += 1
        m = DATC.match(line)
        day = m.group(1) if m else "?"
        if DIAG.search(line):
            diag += 1
            days[day] += 1
        tm = TOOL.search(line)
        if tm:
            calls[tm.group(1)] += 1
            agent_tool_lines += 1

print("日志行数 %d" % lines)
print("cache-diag 行数 %d" % diag)
print("工具调用行数 %d（含重复记录，runner 会打 2 行）" % agent_tool_lines)
print("\n=== 按天 cache-diag（约等于 LLM 请求次数）===")
for d in sorted(days):
    print("%s %d" % (d, days[d]))

print("\n=== 工具真实调用次数（近全量）===")
print("共 %d 种工具被调用，合计 %d 次" % (len(calls), sum(calls.values())))
for n, c in calls.most_common():
    print("%-32s %5d" % (n, c))
