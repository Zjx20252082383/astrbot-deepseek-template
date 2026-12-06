# -*- coding: utf-8 -*-
"""按日统计每轮请求的组成（system / 工具 / 上下文）与缓存命中分布。

数据源：data/logs/astrbot.log 的 [diag] 与 [cache-diag]。
[diag] 给本轮"喂了什么"：sys_chars、sys_cn、ctx_msgs、ctx_chars、ctx_cn、tool_n、tool_chars、tool_cn。
[cache-diag] 给本轮"吃中多少"：in_other、in_cached、out、hit。
两者按 (日期) 聚合，不跨重启对齐，只做结构读数。
"""
import re
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LOG = ROOT / "data" / "logs" / "astrbot.log"

DG = re.compile(
    r"\[diag\] ts=\S+ \S+ sid=\S+ boot=(\d+) seq=(\d+) ctxh=(\S+) ctxprev=(\S+) "
    r"ctxz=(\S+) sys_chars=(\d+) sys_cn=(\d+) ctx_msgs=(\d+) ctx_chars=(\d+) ctx_cn=(\d+) "
    r"tool_n=(\d+) tool_chars=(\d+) tool_cn=(\d+)")
CD = re.compile(
    r"\[cache-diag\](?: boot=\S+ seq=\d+ ctxh=\S+ ctxprev=\S* ctx_msgs=\d+)? "
    r"in_other=(\d+) in_cached=(\d+) out=(\d+) hit=(\d+(?:\.\d+)?)%")
DATE = re.compile(r"^\[(\d{4}-\d{2}-\d{2}) (\d{2}:\d{2}:\d{2})\]")

diag = defaultdict(list)   # day -> [(sys,ctx_msgs,ctx_chars,tool_n,tool_chars)]
cache = defaultdict(list)  # day -> [(other,cached,out,hit)]

for line in LOG.read_text(encoding="utf-8", errors="replace").splitlines():
    d = DATE.match(line)
    if not d:
        continue
    day = d.group(1)
    m = DG.search(line)
    if m:
        diag[day].append((int(m.group(6)), int(m.group(8)), int(m.group(9)),
                          int(m.group(11)), int(m.group(12))))
        continue
    c = CD.search(line)
    if c:
        cache[day].append((int(c.group(1)), int(c.group(2)), int(c.group(3)), float(c.group(4))))


def avg(xs):
    return sum(xs) / len(xs) if xs else 0.0


def mid(xs):
    xs = sorted(xs)
    return xs[len(xs) // 2] if xs else 0


print("日期        轮   sys字符  ctx条  ctx字符  工具数  工具字符  输入均值  命中均值  命中率")
for day in sorted(set(list(diag) + list(cache))):
    rows = diag.get(day, [])
    cs = cache.get(day, [])
    if not cs:
        continue
    ins = [a + b for a, b, c, h in cs]
    print(f"{day}  {len(cs):4d}  {avg([r[0] for r in rows]):7.0f}  {avg([r[1] for r in rows]):5.1f}  "
          f"{avg([r[2] for r in rows]):8.0f}  {avg([r[3] for r in rows]):6.1f}  "
          f"{avg([r[4] for r in rows]):8.0f}  {avg(ins):8.0f}  "
          f"{avg([b for a, b, c, h in cs]):8.0f}  {avg([h for a, b, c, h in cs]):5.1f}%")

print("\n各日 in_cached 最常见的 5 个取值（固定前缀规模）")
for day in sorted(cache):
    cnt = Counter(b for a, b, c, h in cache[day])
    top = "，".join("%d×%d" % (v, n) for v, n in cnt.most_common(5))
    print(f"  {day}  {top}")
