import re, collections
LOG = r"E:\Users\zjx\Desktop\deepseek接QQ小号\data\logs\astrbot.log"
TS = re.compile(r"^\[(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)\]")
FIELD = re.compile(r"([a-z_]+)=([^\s]+)")
rows = []
for ln in open(LOG, encoding="utf-8", errors="replace"):
    if "[cache-diag]" not in ln: continue
    m = TS.match(ln); ts = m.group(1) if m else ""
    if not ts.startswith(("2026-11-19", "2026-11-20")): continue
    kv = dict(FIELD.findall(ln.split("[cache-diag]", 1)[1]))
    def gi(k):
        try: return int(kv.get(k, ""))
        except: return None
    rows.append(dict(ts=ts, ctxh=kv.get("ctxh"), ctxprev=kv.get("ctxprev"),
                     msgs=gi("ctx_msgs"), other=gi("in_other"), cached=gi("in_cached"), out=gi("out")))

def tag(r):
    if not r["ctxprev"] or r["ctxprev"] == "-": return "首轮"
    return "未变" if r["ctxh"] == r["ctxprev"] else "已变"
def hr(r):
    o, c = r["other"], r["cached"]
    if o is None or c is None: return 0
    return c / max(1, o + c)

print("=== 全部 >70% 命中轮次的归属 ===")
for i, r in enumerate(rows):
    if hr(r) > 0.70:
        print(f" {i:>3} {r['ts']} {tag(r)} msgs={r['msgs']} other={r['other']:>5} cached={r['cached']:>6} hit={hr(r)*100:3.0f}%")

print("\n=== 未变组逐条 ===")
for i, r in enumerate(rows):
    if tag(r) == "未变":
        print(f" {i:>3} {r['ts']} msgs={r['msgs']} other={r['other']:>5} cached={r['cached']:>6} hit={hr(r)*100:3.0f}%")
