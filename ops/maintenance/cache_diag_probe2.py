# v2：ctxh vs ctxprev 是同一轮的两个字段（本轮首条指纹 / 上轮首条指纹），前缀未变 = 两者相等
import re, collections, statistics

LOG = r"E:\Users\zjx\Desktop\deepseek接QQ小号\data\logs\astrbot.log"
TS = re.compile(r"^\[(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)\]")
FIELD = re.compile(r"([a-z_]+)=([^\s]+)")

rows = []
with open(LOG, encoding="utf-8", errors="replace") as f:
    for ln in f:
        if "[cache-diag]" not in ln:
            continue
        m = TS.match(ln)
        ts = m.group(1) if m else ""
        if not (ts.startswith("2026-11-19") or ts.startswith("2026-11-20")):
            continue
        kv = dict(FIELD.findall(ln.split("[cache-diag]", 1)[1]))
        def gi(k):
            try: return int(kv.get(k, ""))
            except: return None
        rows.append(dict(ts=ts, ctxh=kv.get("ctxh"), ctxprev=kv.get("ctxprev"),
                         msgs=gi("ctx_msgs"), other=gi("in_other"),
                         cached=gi("in_cached"), out=gi("out")))

print("样本", len(rows), "次调用")

def hr(r):
    o, c = r["other"], r["cached"]
    if o is None or c is None: return None
    return c / max(1, o + c)

# 分组：前缀未变（ctxh==ctxprev）/ 已变 / 首轮（无 ctxprev）
groups = collections.defaultdict(list)
for r in rows:
    if not r["ctxprev"] or r["ctxprev"] == "-":
        g = "首轮/冷启动"
    elif r["ctxh"] == r["ctxprev"]:
        g = "前缀未变"
    else:
        g = "前缀已变"
    h = hr(r)
    if h is not None:
        groups[g].append((r, h))

print("\n=== 前缀是否断裂 × 命中率 ===")
tot_c = tot_o = 0
for g in ["前缀未变", "前缀已变", "首轮/冷启动"]:
    lst = groups.get(g, [])
    if not lst: continue
    cc = sum(r["cached"] for r, _ in lst); oo = sum(r["other"] for r, _ in lst)
    tot_c += cc; tot_o += oo
    print(f"{g:>8}  n={len(lst):>3}  "
          f"平均hit={sum(h for _, h in lst)/len(lst)*100:5.1f}%  "
          f"cached/次={cc/len(lst):>7.0f}  other/次={oo/len(lst):>7.0f}  "
          f"费用={oo*2/1e6 + cc*0.04/1e6 + sum(r['out'] for r,_ in lst)*8/1e6:.4f}元")
print(f"  合计 cached={tot_c} other={tot_o} 总hit={tot_c/(tot_c+tot_o)*100:.1f}%")

# 窗口条数 vs 前缀断裂
print("\n=== ctx_msgs × 前缀状态 ===")
cross = collections.Counter()
for r in rows:
    key = "首轮" if not r["ctxprev"] or r["ctxprev"] == "-" else ("未变" if r["ctxh"] == r["ctxprev"] else "已变")
    cross[(r["msgs"], key)] += 1
for m in sorted(x[0] for x in cross if x[0]):
    line = f"  msgs={m:>3}: "
    for k in ["未变", "已变", "首轮"]:
        if (m, k) in cross: line += f"{k}={cross[(m,k)]:>3}  "
    print(line)

# 单次被命中的量：是否恒定在固定前缀规模
print("\n=== 命中量分布（看是否恒定=固定前缀）===")
cls = collections.Counter()
for r in rows:
    c = r["cached"]
    if c is None: continue
    cls[min(c // 512 * 512, 4096)] += 1
for b in sorted(cls):
    print(f"  cached≈{b:>4}-{b+511:<4} : {cls[b]:>3} 次")

# 高命中样本 vs 低命中样本对比
print("\n=== >75% 命中的样本（对照）===")
hi = [(r, h) for r, h in [(r, hr(r)) for r in rows] if h and h > 0.75]
print(f"  共 {len(hi)} 次")
for r, h in hi[:8]:
    print(f"    {r['ts']} msgs={r['msgs']} other={r['other']} cached={r['cached']} hit={h*100:.0f}%")
print("\n=== 0-10% 命中的样本 ===")
lo = [(r, h) for r, h in [(r, hr(r)) for r in rows] if h is not None and h < 0.10]
print(f"  共 {len(lo)} 次，累计 other={sum(r['other'] for r,_ in lo)}")
for r, h in lo[:8]:
    print(f"    {r['ts']} msgs={r['msgs']} other={r['other']} cached={r['cached']} hit={h*100:.0f}%")

# 若把这些轮的首条固定住，理论能省多少
print("\n=== 反事实 ===")
kept_o = sum(r["other"] for g in ["前缀未变", "首轮/冷启动"] for r, _ in groups.get(g, []))
chg = groups.get("前缀已变", [])
print(f"  前缀已变 {len(chg)} 轮，其 other 合计 {sum(r['other'] for r,_ in chg)} token")
print(f"  若这些轮的 other 也按 46.8% 命中折算，可少算约 {sum(r['other'] for r,_ in chg)*0.468:.0f} token ≈ {sum(r['other'] for r,_ in chg)*0.468*(2-0.04)/1e6:.3f} 元")
