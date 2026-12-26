# -*- coding: utf-8 -*-
"""按天 + 最近逐次统计 [cache-diag] 的真实 token 与缓存命中，折算成钱。
"""
import re
import collections
from pathlib import Path

LOG = Path(r"E:\Users\zjx\Desktop\deepseek接QQ小号\data\logs\astrbot.log")
CD = re.compile(
    r"\[cache-diag\] boot=(\S+) seq=(\d+) ctxh=(\S+) ctxprev=(\S*) ctx_msgs=(\d+) "
    r"in_other=(\d+) in_cached=(\d+) out=(\d+) hit=(\d+(?:\.\d+)?)%")
R_MISS, R_HIT, R_OUT = 2.0, 0.04, 8.0   # 元/百万 token（百炼 flash 忙时）


def cost(other, cached, out):
    return (other * R_MISS + cached * R_HIT + out * R_OUT) / 1e6


rows = []
for ln in LOG.read_text(encoding="utf-8", errors="replace").splitlines():
    m = CD.search(ln)
    if not m:
        continue
    day = ln[1:11] if ln.startswith("[") else "?"
    rows.append((day, int(m.group(6)), int(m.group(7)), int(m.group(8)),
                 float(m.group(9)), m.group(5)))

days = collections.OrderedDict()
for d, o, c, out, hit, ctx in rows:
    a = days.setdefault(d, [0, 0, 0, 0])
    a[0] += 1
    a[1] += o
    a[2] += c
    a[3] += out

print("日期        调用  未命中输入   命中输入   输出   命中率   当日成本(元)")
for d, a in list(days.items())[-12:]:
    hit = a[2] / (a[1] + a[2]) * 100 if a[1] + a[2] else 0
    print(f"{d}  {a[0]:>4}  {a[1]:>10}  {a[2]:>9}  {a[3]:>5}  {hit:5.1f}%  {cost(a[1], a[2], a[3]):.3f}")
print("总计 %.2f 元 / %d 次调用 / %d 天" % (
    sum(cost(*a[:3]) for a in days.values()), len(rows), len(days)))
print()
print("最近 15 次调用（含上下文条数 ctx_msgs）：")
for d, o, c, out, hit, ctx in rows[-15:]:
    print(f"  {d} ctx={ctx:>4} in_other={o:>5} in_cached={c:>6} out={out:>4} "
          f"hit={hit:5.1f}%  cost={cost(o, c, out):.5f}元")
