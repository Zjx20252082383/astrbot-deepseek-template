# 诊断缓存命中率偏低的原因：前缀链连续性 / boot 次数 / hit 分布 / 与 ctx_msgs 关系
import re, os, collections, statistics

LOG = r"E:\Users\zjx\Desktop\deepseek接QQ小号\data\logs\astrbot.log"
D1 = "2026-11-19"
D2 = "2026-11-20"

TS = re.compile(r"^\[(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)\]")
# 宽松解析各行字段
FIELD = re.compile(r"([a-z_]+)=([^\s]+)")

rows = []
with open(LOG, encoding="utf-8", errors="replace") as f:
    for ln in f:
        if "[cache-diag]" not in ln:
            continue
        tsm = TS.match(ln)
        ts = tsm.group(1) if tsm else ""
        if not (ts.startswith(D1) or ts.startswith(D2)):
            continue
        seg = ln.split("[cache-diag]", 1)[1]
        kv = dict(FIELD.findall(seg))
        def gi(k):
            try: return int(kv.get(k, ""))
            except: return None
        rows.append(dict(ts=ts, boot=kv.get("boot"), seq=kv.get("seq"),
                         ctxh=kv.get("ctxh"), ctxprev=kv.get("ctxprev"),
                         ctx_msgs=gi("ctx_msgs"), in_other=gi("in_other"),
                         in_cached=gi("in_cached"), out=gi("out"), hit=kv.get("hit")))

print("cache-diag 行数:", len(rows))

# 1. hit 分布
buckets = {"0%": 0, "0-25%": 0, "25-50%": 0, "50-75%": 0, "75-95%": 0, ">95%": 0}
hits = []
zero_rows = []
for r in rows:
    o, c = r["in_other"], r["in_cached"]
    if o is None or c is None:
        continue
    tot = o + c
    h = c / tot if tot else 0
    hits.append(h)
    if c == 0:
        buckets["0%"] += 1
        zero_rows.append(r)
    elif h < 0.25: buckets["0-25%"] += 1
    elif h < 0.5: buckets["25-50%"] += 1
    elif h < 0.75: buckets["50-75%"] += 1
    elif h < 0.95: buckets["75-95%"] += 1
    else: buckets[">95%"] += 1

print("\n=== 单次 hit 率分布 ===")
for k, v in buckets.items():
    print(f"  {k:>8}: {v:>3} 次  {v/max(1,len(hits))*100:5.1f}%")
print(f"  中位数 {statistics.median(hits)*100:.1f}%  均值 {sum(hits)/len(hits)*100:.1f}%")

# 2. boot 变化（进程重启会让缓存全丢）
print("\n=== boot ===")
boots = collections.Counter(r["boot"] for r in rows)
print(" boot 取值数:", len(boots), "  明细:", boots.most_common(6))

# 3. 前缀链：ctxprev 是否等于上一条 ctxh
chain_bad = []
for i in range(1, len(rows)):
    prev, cur = rows[i-1], rows[i]
    if cur["ctxprev"] and prev["ctxh"] and cur["ctxprev"] != prev["ctxh"]:
        chain_bad.append((cur["ts"], prev["ctxh"], cur["ctxprev"]))
print("\n=== 前缀链 ===")
print(f"  相邻两条 ctxprev != 上条 ctxh 的次数: {len(chain_bad)} / {len(rows)-1}")
for t in chain_bad[:8]:
    print(f"    {t[0]} 上条ctxh={t[1]} 本条ctxprev={t[2]}")

# 4. 命中率 vs ctx_msgs / in_cached 绝对值
print("\n=== 命中量 vs 上下文条数 ===")
by_msgs = collections.defaultdict(list)
for r in rows:
    if r["ctx_msgs"] is not None and r["in_cached"] is not None:
        by_msgs[r["ctx_msgs"]].append((r["in_cached"], r["in_other"]))
for m in sorted(by_msgs)[:14]:
    lst = by_msgs[m]
    cc = sum(x[0] for x in lst); oo = sum(x[1] for x in lst)
    print(f"  ctx_msgs={m:>3} n={len(lst):>3} cached合计={cc:>7} other合计={oo:>8} hit={cc/max(1,cc+oo)*100:5.1f}%")

# 5. 零命中样本
print("\n=== 零缓存命中（in_cached=0）样本 ===")
print(f"  共 {len(zero_rows)} 次，累计 other token = {sum(r['in_other'] or 0 for r in zero_rows)}")
for r in zero_rows[:10]:
    print(f"    {r['ts']} msgs={r['ctx_msgs']} other={r['in_other']} out={r['out']} hit={r['hit']}")

# 6. 时间间隔与命中率关系（间隔长 => 缓存过期）
print("\n=== 相邻调用间隔 vs 命中率 ===")
import datetime
def pt(s): return datetime.datetime.strptime(s, "%Y-%m-%d %H:%M:%S")
gaps = []
for i in range(1, len(rows)):
    a, b = rows[i-1], rows[i]
    o, c = b["in_other"], b["in_cached"]
    if o is None or c is None: continue
    try: g = (pt(b["ts"]) - pt(a["ts"])).total_seconds()
    except: continue
    gaps.append((g, c/max(1,o+c)))
for lo, hi in [(0,30),(30,120),(120,600),(600,3600),(3600,10**9)]:
    sub = [h for g,h in gaps if lo<=g<hi]
    if sub:
        print(f"  间隔 {lo:>4}-{hi if hi<10**8 else 'inf':>5}s  n={len(sub):>3}  平均hit={sum(sub)/len(sub)*100:5.1f}%")
