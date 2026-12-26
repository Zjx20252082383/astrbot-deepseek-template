# -*- coding: utf-8 -*-
"""从 astrbot.log 提取当前注册的函数工具清单 + 粗略使用次数（供砍工具排序）。
"""
import re
import collections
from pathlib import Path

LOG = Path(r"E:\Users\zjx\Desktop\deepseek接QQ小号\data\logs\astrbot.log")
ADD = re.compile(r"添加函数调用工具[:：]\s*([A-Za-z0-9_\-\.]+)")

lines = LOG.read_text(encoding="utf-8", errors="replace").splitlines()

# 最后一次启动（最近一次批量“添加”）里的清单
last_boot_names = []
for ln in lines:
    m = ADD.search(ln)
    if m:
        last_boot_names.append((ln[:20], m.group(1)))

# 连续时间段：取最后一段连续添加（同一秒附近）
if last_boot_names:
    tail_ts = last_boot_names[-1][0]
    names = []
    for ts, n in reversed(last_boot_names):
        if ts < tail_ts[:13]:  # 同一小时外就停
            break
        names.append(n)
    names = list(reversed(names))
else:
    names = []

print("本次注册工具数 =", len(names))

# 粗略使用次数：日志里除“添加函数调用工具”以外提到该名字的行数
counts = collections.Counter()
other = collections.Counter()
for ln in lines:
    if ADD.search(ln):
        continue
    for n in names:
        if n in ln:
            other[n] += 1

for n, c in sorted(other.items(), key=lambda x: -x[1]):
    print(f"{c:>5}  {n}")
print("--- 从未在日志里出现（除了注册那一行）---")
print(", ".join(n for n in names if other[n] == 0))
