# -*- coding: utf-8 -*-
"""账单概览：按天/小时/分钟聚合扣费流水。
"""
import csv
import io
import pathlib
from collections import Counter, defaultdict
from decimal import Decimal

SRC = pathlib.Path(r"C:\Users\zjx\AppData\Local\Temp\coupon_use_flow.csv")
raw = SRC.read_bytes().decode("utf-8-sig", errors="replace")
sample = raw[:600]
delim = "\t" if sample.count("\t") > sample.count(",") else ","
rows = list(csv.reader(io.StringIO(raw), delimiter=delim))
hdr = [h.strip() for h in rows[0]]
print("分隔符:", repr(delim), "列:", hdr, "行数:", len(rows) - 1)

idx = {h: i for i, h in enumerate(hdr)}
recs = []
bad = 0
for r in rows[1:]:
    if not r or not r[0].strip():
        continue
    try:
        t = r[idx["处理时间"]].strip()
        amt = Decimal(r[idx["处理金额"]].strip())
    except Exception:
        bad += 1
        continue
    recs.append({
        "t": t,
        "day": t[:10],
        "hh": t[11:13],
        "amt": amt,
        "type": r[idx["商品名称"]].strip(),
        "kind": r[idx["交易类型"]].strip(),
        "bal": r[idx["当前余额"]].strip(),
        "no": r[idx["订单号/账单号"]].strip(),
    })

print("有效行:", len(recs), "跳过:", bad, "时间范围:", recs[0]["t"], "→", recs[-1]["t"])
print("借方合计(元):", float(sum((-x["amt"] for x in recs if x["amt"] < 0))))
print("贷方合计(元):", float(sum((x["amt"] for x in recs if x["amt"] > 0))))
print("商品名称:", Counter(x["type"] for x in recs).most_common(6))
print("交易类型:", Counter(x["kind"] for x in recs).most_common(6))
print("余额首尾:", recs[0]["bal"], "→", recs[-1]["bal"])

by_day = defaultdict(lambda: [Decimal(0), 0])
by_day_h = defaultdict(lambda: [Decimal(0), 0])
for x in recs:
    by_day[x["day"]][0] += -x["amt"]
    by_day[x["day"]][1] += 1
    k = (x["day"], x["hh"])
    by_day_h[k][0] += -x["amt"]
    by_day_h[k][1] += 1

print("\n按天:")
for d in sorted(by_day):
    v, n = by_day[d]
    print(f"  {d}  扣费 {float(v):9.4f} 元   {n:5d} 笔   均笔 {float(v / n):.6f}")

print("\n单笔最大 15 笔:")
for x in sorted(recs, key=lambda z: z["amt"])[:15]:
    print(f"  {x['t']}  {-float(x['amt']):9.5f} 元  余额 {x['bal']}")

print("\n按小时(仅列扣费>0.05元):")
for (d, hh) in sorted(by_day_h):
    v, n = by_day_h[(d, hh)]
    if v > Decimal("0.05"):
        print(f"  {d} {hh}时  {float(v):8.4f} 元  {n:4d} 笔")

# 分钟级密集统计：找出同一分钟集中扣费
by_min = defaultdict(lambda: [Decimal(0), 0])
for x in recs:
    by_min[x["t"][:16]][0] += -x["amt"]
    by_min[x["t"][:16]][1] += 1
print("\n最贵的 12 分钟:")
for m in sorted(by_min, key=lambda k: -by_min[k][0])[:12]:
    v, n = by_min[m]
    print(f"  {m}  {float(v):7.4f} 元  {n:3d} 笔")
