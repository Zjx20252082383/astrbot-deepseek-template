# -*- coding: utf-8 -*-
"""把 [cache-diag] 的真实 token 折算成钱，与百炼账单逐小时对齐，并归因到活动。
"""
import csv
import io
import json
import pathlib
import re
from collections import Counter, defaultdict
from decimal import Decimal

PROJ = pathlib.Path(r"E:\Users\zjx\Desktop\deepseek接QQ小号")
BILL = pathlib.Path(r"C:\Users\zjx\AppData\Local\Temp\coupon_use_flow.csv")
LOG = PROJ / "data" / "logs" / "astrbot.log"
OUT = PROJ / "ops" / "maintenance" / "bill_vs_log.json"

DAYS = ("2026-11-19", "2026-11-20")
# 百炼 deepseek-v4.1-flash-1017 单价（元/百万 token）
P_BUSY = {"other": 2.0, "cached": 0.04, "out": 8.0}
P_IDLE = {"other": 1.0, "cached": 0.02, "out": 4.0}   # 闲时五折

# ---------- 1. 账单 ----------
raw = BILL.read_bytes().decode("utf-8-sig", errors="replace")
rows = list(csv.reader(io.StringIO(raw)))
hdr = [h.strip() for h in rows[0]]
idx = {h: i for i, h in enumerate(hdr)}
bills = []
for r in rows[1:]:
    if not r or not r[0].strip():
        continue
    t = r[idx["处理时间"]].strip()
    if not any(t.startswith(d) for d in DAYS):
        continue
    bills.append({"t": t, "amt": float(Decimal(r[idx["处理金额"]].strip()))})

bill_by_h = defaultdict(float)
for b in bills:
    bill_by_h[b["t"][:13]] += -b["amt"]
bill_by_day = defaultdict(float)
for b in bills:
    bill_by_day[b["t"][:10]] += -b["amt"]

# ---------- 2. 日志 ----------
lines = LOG.read_text(encoding="utf-8", errors="replace").splitlines()
sel = [ln for ln in lines if any(d in ln[:24] for d in DAYS)]

CD = re.compile(
    r"^\[(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)\].*?\[cache-diag\].*?"
    r"seq=(\d+).*?ctx_msgs=(\d+).*?in_other=(\d+).*?in_cached=(\d+).*?out=(\d+)")
calls = []
for ln in sel:
    m = CD.search(ln)
    if not m:
        continue
    ts, seq, ctx_msgs, io_, ic, o = m.groups()
    calls.append({"t": ts, "seq": int(seq), "ctx_msgs": int(ctx_msgs),
                  "other": int(io_), "cached": int(ic), "out": int(o)})

print(f"账单 {len(bills)} 笔 / {len(calls)} 条 cache-diag")

def cost(c, price):
    return (c["other"] * price["other"] + c["cached"] * price["cached"]
            + c["out"] * price["out"]) / 1e6

# ---------- 3. 逐小时对账 ----------
call_by_h = defaultdict(float)
tok_by_h = defaultdict(lambda: [0, 0, 0])
for c in calls:
    h = c["t"][:13]
    call_by_h[h] += cost(c, P_BUSY)
    tok_by_h[h][0] += c["other"]; tok_by_h[h][1] += c["cached"]; tok_by_h[h][2] += c["out"]

print("\n小时        账单(元)  日志按忙时价(元)  比值  调用数  未命中tok  命中tok  输出tok")
hours = sorted(set(list(bill_by_h) + list(call_by_h)))
ratio_rows = []
for h in hours:
    b = bill_by_h.get(h, 0.0)
    l = call_by_h.get(h, 0.0)
    tk = tok_by_h.get(h, [0, 0, 0])
    n = sum(1 for c in calls if c["t"][:13] == h)
    r = (l / b) if b > 0.01 else 0.0
    ratio_rows.append((h, b, l, r, n))
    print(f"{h}  {b:8.4f}  {l:11.4f}  {r:5.2f}  {n:4d}  {tk[0]:8d} {tk[1]:8d} {tk[2]:6d}")

tot_bill = sum(bill_by_day.values())
tot_log = sum(cost(c, P_BUSY) for c in calls)
print(f"\n两天账单合计 {tot_bill:.4f} 元；日志按忙时价折算 {tot_log:.4f} 元；比值 {tot_log / tot_bill:.2f}")
print(f"未命中 token 总量 {sum(c['other'] for c in calls)/1e6:.2f} M，命中 {sum(c['cached'] for c in calls)/1e6:.2f} M，输出 {sum(c['out'] for c in calls)/1e6:.3f} M")

# 单次调用成本分布
costs = sorted((cost(c, P_BUSY), c) for c in calls)
print("\n最贵的 10 次调用：")
for v, c in costs[-10:][::-1]:
    print(f"  {c['t']}  {v:.5f} 元  in_other={c['other']:6d} in_cached={c['cached']:6d} out={c['out']:4d} ctx_msgs={c['ctx_msgs']}")

# ---------- 4. 归因：每条调用往前 180 秒内的最近活动 ----------
act_pat = [
    ("抖音·巡逻回评", re.compile(r"douyin_patrol|patrol|回评")),
    ("抖音·取数/搜索", re.compile(r"douyin_search|douyin_feed|read_douyin_comments|douyin_browse")),
    ("抖音·发作品", re.compile(r"post_douyin")),
    ("定时/简报/日记", re.compile(r"晨间|简报|日报|diary|日记|cron|定时")),
    ("工具调用", re.compile(r"Agent 使用工具")),
    ("QQ 真人对话", re.compile(r"\[qq\(aiocqhttp\)\] .*?(冰裂纹|10000001)")),
    ("QQ 群聊", re.compile(r"\[qq\(aiocqhttp\)\] .*?群|group")),
]

stamped = []
for ln in sel:
    m = re.match(r"^\[(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)\]", ln)
    if m:
        stamped.append((m.group(1), ln))

import bisect
times = [s[0] for s in stamped]
attr = Counter()
attr_cost = defaultdict(float)
for c in calls:
    i = bisect.bisect_right(times, c["t"]) - 1
    label = "后台/自省"
    for back in range(i, max(-1, i - 40), -1):
        ln = stamped[back][1]
        if "cache-diag" in ln:
            continue
        hit = None
        for name, pat in act_pat:
            if pat.search(ln):
                hit = name
                break
        if hit:
            label = hit
            break
    attr[label] += 1
    attr_cost[label] += cost(c, P_BUSY)

print("\n归因（按前后文最近活动推断）：")
for k, v in sorted(attr_cost.items(), key=lambda x: -x[1]):
    print(f"  {k:16s} {v:7.4f} 元  {attr[k]:4d} 次")

OUT.write_text(json.dumps({
    "bills": bills,
    "calls": calls,
    "hourly": ratio_rows,
    "attr": {k: [attr[k], attr_cost[k]] for k in attr},
    "tot_bill": tot_bill,
    "tot_log_busy": tot_log,
}, ensure_ascii=False), encoding="utf-8")
print("\n已写", OUT)
