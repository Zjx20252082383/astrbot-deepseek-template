"""统计今天所有 cache-diag：请求数、三类 token 总量，反推单价。"""

import re

LOG = r"E:\Users\zjx\Desktop\deepseek接QQ小号\data\logs\astrbot.log"
DIAG = re.compile(r"\[cache-diag\] boot=(\d+) seq=(\d+).*?in_other=(\d+) in_cached=(\d+) out=(\d+) hit=([\d.]+)%")
TS = re.compile(r"\[(\d{4}-\d{2}-\d{2}) (\d{2}:\d{2}:\d{2})\]")
SID = re.compile(r"\[diag\] ts=.*? sid=(\S+)")

reqs = []
with open(LOG, encoding="utf-8", errors="replace") as f:
    for ln in f:
        m = TS.search(ln)
        if not m or m.group(1) != "2026-11-21":
            continue
        d = DIAG.search(ln)
        if d:
            reqs.append((m.group(2), int(d.group(3)), int(d.group(4)), int(d.group(5))))

print("cache-diag 条数（=今天的模型请求次数）", len(reqs))
io = sum(r[1] for r in reqs)
ic = sum(r[2] for r in reqs)
o = sum(r[3] for r in reqs)
print("输入未命中 %d，命中 %d，输出 %d，合计 %d token" % (io, ic, o, io + ic + o))
print("整体命中率 %.1f%%" % (100 * ic / max(1, io + ic)))

COST = 1.7987
per_req = COST / len(reqs)
print("平均每请求 %.4f 元" % per_req)
print("若输出按 2 元/百万、未命中输入 1 元/百万、命中输入 0.1 元/百万：")
est = (io * 1e-6 + ic * 0.1e-6 + o * 2e-6)
print("  推算 %.4f 元" % est)
print("若输出按 0.8、未命中 0.8、命中 0.08：推算 %.4f 元" % (io * 0.8e-6 + ic * 0.08e-6 + o * 0.8e-6))

big = [r for r in reqs if r[1] > 20000]
print("单请求未命中 >2 万 token 的：", len(big), big[:6])
