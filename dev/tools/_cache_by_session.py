"""按会话拆缓存命中：判断 68.7% 是"真错位"还是"多会话混在一起算"。

diag 有 sid（会话前 12 字符），cache-diag 没有，用 boot+seq 关联。
"""

import os
import re
import statistics as st
from collections import defaultdict

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
LOG = os.path.join(ROOT, "data", "logs", "astrbot.log")

SID = re.compile(r"sid=(\S+)")
BOOT = re.compile(r"boot=(\d+)")
SEQ = re.compile(r"seq=(\d+)")
IO = re.compile(r"in_other=(\d+)")
IC = re.compile(r"in_cached=(\d+)")
CTX = re.compile(r"ctx_msgs=(\d+)")
CTXH = re.compile(r"ctxh=(\w+)")
CTXP = re.compile(r"ctxprev=(\w+)")

diag, cache = {}, {}
for line in open(LOG, encoding="utf-8", errors="ignore"):
    ts = line[1:17]
    b = BOOT.search(line)
    s = SEQ.search(line)
    if not (b and s):
        continue
    k = (b.group(1), s.group(1))
    if "[diag]" in line:
        m = SID.search(line)
        c = CTX.search(line)
        h = CTXH.search(line)
        p = CTXP.search(line)
        diag[k] = {"ts": ts, "sid": m.group(1) if m else "?",
                   "ctx": int(c.group(1)) if c else 0,
                   "same": (h.group(1) == p.group(1)) if (h and p and p.group(1)) else None}
    elif "[cache-diag]" in line:
        io, ic = IO.search(line), IC.search(line)
        if io and ic:
            cache[k] = (int(io.group(1)), int(ic.group(1)))

rows = []
for k, (io, ic) in cache.items():
    d = diag.get(k)
    if not d:
        continue
    rows.append({"ts": d["ts"], "sid": d["sid"], "io": io, "ic": ic,
                 "prompt": io + ic, "ctx": d["ctx"], "same": d["same"]})

print("样本 %d 轮" % len(rows))
by_sid = defaultdict(list)
for r in rows:
    by_sid[r["sid"]].append(r)

print("\n== 按会话（今日为主，只看 >=3 轮的）")
print("%-14s %5s %8s %9s %8s %6s" % ("会话", "轮数", "输入均值", "命中均值", "命中率", "错位率"))
for sid, g in sorted(by_sid.items(), key=lambda kv: -len(kv[1])):
    if len(g) < 3:
        continue
    hit = st.mean([r["ic"] / r["prompt"] for r in g]) * 100
    mism = [r for r in g if r["same"] is False]
    print("%-14s %5d %8.0f %9.0f %7.1f%% %5.0f%%"
          % (sid[:12], len(g), st.mean([r["prompt"] for r in g]),
             st.mean([r["ic"] for r in g]), hit,
             len(mism) / max(1, len([r for r in g if r["same"] is not None])) * 100))

print("\n== 同一会话内连续两轮的 cached 变化（升=上一轮内容进了缓存）")
for sid, g in sorted(by_sid.items(), key=lambda kv: -len(kv[1]))[:4]:
    if len(g) < 4:
        continue
    seq = g[-6:]
    print("  %s: %s" % (sid[:12], " → ".join(str(r["ic"]) for r in seq)))

big = [r for r in rows if r["prompt"] > 12000]
print("\n== 超长轮（>12000 token）：%d 轮，输入均值 %.0f" %
      (len(big), st.mean([r["prompt"] for r in big]) if big else 0))
