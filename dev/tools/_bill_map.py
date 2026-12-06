"""今日日志全景：模型清单、请求/固结/工具次数、按小时分布。"""

import collections
import re

LOG = r"E:\Users\zjx\Desktop\deepseek接QQ小号\data\logs\astrbot.log"
TS = re.compile(r"\[(\d{4}-\d{2}-\d{2}) (\d{2}:\d{2}:\d{2})\]")
DIAG = re.compile(r"\[cache-diag\].*?in_other=(\d+) in_cached=(\d+) out=(\d+)")
PROV = re.compile(r"载入 openai_chat_completion\(([^)]+)\)")
TOOL = re.compile(r"使用工具：([a-z_0-9]+)")

diag = collections.defaultdict(lambda: [0, 0, 0, 0])
prov = collections.Counter()
tools = collections.Counter()
mem, dream, dy = 0, 0, 0
with open(LOG, encoding="utf-8", errors="replace") as f:
    for ln in f:
        m = TS.search(ln)
        if not m or m.group(1) != "2026-11-21":
            continue
        h = m.group(2)[:2]
        p = PROV.search(ln)
        if p:
            prov[p.group(1)] += 1
        d = DIAG.search(ln)
        if d:
            cell = diag[h]
            cell[0] += 1
            cell[1] += int(d.group(1))
            cell[2] += int(d.group(2))
            cell[3] += int(d.group(3))
        t = TOOL.search(ln)
        if t:
            tools[t.group(1)] += 1
        if "固结" in ln or "memoryv2" in ln:
            mem += 1
        if "dream" in ln or "做梦" in ln:
            dream += 1
        if "douyin" in ln.lower():
            dy += 1

print("今天载入过的 provider（次数）：")
for k, v in prov.most_common():
    print("  %-45s %d" % (k, v))

print("\n每小时请求数 / token（未命中·命中·输出）：")
for h in sorted(diag):
    c = diag[h]
    print("  %s 时  请求 %3d  未命中 %6d  命中 %6d  输出 %5d" % (h, c[0], c[1], c[2], c[3]))

print("\n工具调用前 12：", tools.most_common(12))
print("memoryv2 相关行 %d，dream 相关 %d，douyin 相关 %d" % (mem, dream, dy))
