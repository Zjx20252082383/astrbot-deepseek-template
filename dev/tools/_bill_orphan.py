"""把账单每一笔按时间贴近最近的 cache-diag，区分「主对话请求」与「孤儿计费」。"""

import bisect
import collections
import csv
import re

LOG = r"E:\Users\zjx\Desktop\deepseek接QQ小号\data\logs\astrbot.log"
CSV = r"E:\Users\zjx\Desktop\deepseek接QQ小号\docs\bills\coupon_use_flow_20261121.csv"
TS = re.compile(r"\[(\d{4}-\d{2}-\d{2}) (\d{2}:\d{2}:\d{2})\]")
DIAG = re.compile(r"\[cache-diag\]")


def sec(t):
    h, m, s = t.split(":")
    return int(h) * 3600 + int(m) * 60 + int(s)


diag = []
with open(LOG, encoding="utf-8", errors="replace") as f:
    for ln in f:
        m = TS.search(ln)
        if not m or m.group(1) != "2026-11-21" or not DIAG.search(ln):
            continue
        diag.append(sec(m.group(2)))
diag = sorted(set(diag))

rows = []
with open(CSV, encoding="utf-8-sig", newline="") as f:
    r = csv.reader((ln.replace("\t", " ") for ln in f))
    next(r)
    for line in r:
        if len(line) < 8:
            continue
        try:
            rows.append((sec(line[1].strip()[11:19]), float(line[5])))
        except Exception:
            pass

near, far = 0.0, 0.0
orph = []
for t, amt in rows:
    i = bisect.bisect_left(diag, t)
    d = min(abs(t - diag[j]) for j in (i - 1, i) if 0 <= j < len(diag))
    if d <= 12:
        near += -amt
    else:
        far += -amt
        orph.append((t, -amt, d))

print("总笔数 %d，总金额 %.4f" % (len(rows), -sum(a for _, a in rows)))
print("贴近请求(<=12s) %.4f 元 / %d 笔" % (near, len(rows) - len(orph)))
print("孤儿(>12s)     %.4f 元 / %d 笔" % (far, len(orph)))
print("\n孤儿明细（时间 金额 距最近请求秒）：")
for t, a, d in sorted(orph, key=lambda x: -x[1])[:20]:
    print("  %02d:%02d:%02d  %.4f 元  %+5.0f 秒" % (t // 3600, t // 60 % 60, t % 60, a, -d))
