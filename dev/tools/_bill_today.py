"""解析今天的券流水：总花费、按小时、按金额档、异常大额。"""

import collections
import csv
import io
import os
import urllib.request

URL = "https://aka.doubaocdn.com/s/iUREpf61Hq"
OUT = r"E:\Users\zjx\Desktop\deepseek接QQ小号\docs\bills\coupon_use_flow_20261121.csv"


def get():
    if os.path.exists(OUT) and os.path.getsize(OUT) > 1000:
        return OUT
    raw = urllib.request.urlopen(URL, timeout=20).read()
    with open(OUT, "wb") as f:
        f.write(raw)
    return OUT


p = get()
rows = []
with io.open(p, encoding="utf-8-sig", newline="") as f:
    r = csv.reader((ln.replace("\t", " ") for ln in f))
    head = [c.strip() for c in next(r)]
    for line in r:
        if len(line) < 8:
            continue
        try:
            rows.append(dict(t=line[1].strip(), amt=float(line[5]), bal=float(line[6]),
                             item=line[11].strip() if len(line) > 11 else ""))
        except Exception:
            continue

print("行数", len(rows), "首", rows[0]["t"], "末", rows[-1]["t"])
total = -sum(x["amt"] for x in rows)
print("合计扣款 %.4f 元" % total)
print("余额 %.4f → %.4f，差 %.4f 元" % (min(x["bal"] for x in rows),
                                     rows[-1]["bal"], rows[0]["bal"] - rows[-1]["bal"]))
print("商品种类：", collections.Counter(x["item"] for x in rows).most_common(5))

byhour = collections.defaultdict(float)
byhour_n = collections.Counter()
for x in rows:
    h = x["t"][11:13]
    byhour[h] += -x["amt"]
    byhour_n[h] += 1
print("\n按小时（金额 / 笔数）：")
for h in sorted(byhour):
    print("  %s 时  %.3f 元  %3d 笔" % (h, byhour[h], byhour_n[h]))

print("\n单笔 ≥0.05 元的：")
for x in sorted(rows, key=lambda y: y["amt"])[:12]:
    print("  %s  %.4f 元  余额 %.4f" % (x["t"], -x["amt"], x["bal"]))

big = [x for x in rows if -x["amt"] >= 0.05]
print("大额合计 %.4f 元，占比 %.1f%%" % (sum(-x["amt"] for x in big),
                                      100 * sum(-x["amt"] for x in big) / total))
