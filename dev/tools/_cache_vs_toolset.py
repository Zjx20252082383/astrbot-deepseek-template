# -*- coding: utf-8 -*-
"""把"工具集是否变"与"缓存命中多少"配到同一次请求上。

做法：按日志时间顺序，维护最近一次 [toolrag] 动态裁剪的保留列表与 [diag] 的 sys_chars；
遇到 [cache-diag] 时，用当时的状态给这次请求打标签：
  - keep_same   ：保留列表与上一次完全相同
  - keep_changed：保留列表变了
  - sys_same / sys_changed：system 字符数与上一次相同/不同
输出各组的命中量与命中率，用来判定"命中率低"是工具抖动、还是 system 抖动、还是两者都不是。
"""
import re
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LOG = ROOT / "data" / "logs" / "astrbot.log"

TR = re.compile(r"\[toolrag\] 动态裁剪 \d+→\d+，schema \d+→\d+（省 \d+，[\d.]+%）cn=\d+ 保留=([^\s]+)")
DG = re.compile(r"\[diag\][^\n]*sys_chars=(\d+)")
CD = re.compile(r"\[cache-diag\](?: boot=\S+ seq=\d+ ctxh=(\S+) ctxprev=(\S*) ctx_msgs=\d+)? "
                r"in_other=(\d+) in_cached=(\d+) out=(\d+) hit=([0-9.]+)%")
DATE = re.compile(r"^\[(\d{4}-\d{2}-\d{2}) (\d{2}:\d{2}:\d{2})\]")

last_keep = None
last_sys = None
pending_keep = None          # 本次请求刚打的裁剪结果
pending_sys = None
groups = defaultdict(list)

for line in LOG.read_text(encoding="utf-8", errors="replace").splitlines():
    d = DATE.match(line)
    if not d:
        continue
    day, clock = d.group(1), d.group(2)
    t = TR.search(line)
    if t:
        pending_keep = t.group(1).split(",")
        continue
    g = DG.search(line)
    if g:
        pending_sys = int(g.group(1))
        continue
    c = CD.search(line)
    if not c:
        continue
    if pending_sys is None or pending_keep is None:
        continue
    ktag = "keep_first" if last_keep is None else ("keep_same" if pending_keep == last_keep else "keep_changed")
    stag = "sys_first" if last_sys is None else ("sys_same" if pending_sys == last_sys else "sys_changed")
    groups[(ktag, stag)].append((int(c.group(3)) + int(c.group(4)), int(c.group(4)), float(c.group(6)))
                                if c.lastindex == 6 else
                                (int(c.group(1)) + int(c.group(2)), int(c.group(2)), float(c.group(4))))
    last_keep = pending_keep
    last_sys = pending_sys
    pending_keep = None
    pending_sys = None

def avg(xs):
    return sum(xs) / len(xs) if xs else 0.0


print("%-32s %5s %9s %9s %8s" % ("组合", "轮数", "输入均值", "命中均值", "命中率"))
for k in sorted(groups):
    rows = groups[k]
    ins = [r[0] for r in rows]
    caches = [r[1] for r in rows]
    print("%-32s %5d %9.0f %9.0f %7.1f%%" % (k[0] + " + " + k[1], len(rows), avg(ins), avg(caches), avg([r[2] for r in rows])))

print("\n对照：工具集相同 vs 变了（不分 sys）")
for kk in ("keep_same", "keep_changed"):
    rows = [r for k, v in groups.items() if k[0] == kk for r in v]
    print("  %-14s n=%3d 输入=%7.0f 命中=%7.0f 命中率=%5.1f%%"
          % (kk, len(rows), avg([r[0] for r in rows]), avg([r[1] for r in rows]), avg([r[2] for r in rows])))

print("\n对照：system 相同 vs 变了（不分 keep）")
for ss in ("sys_same", "sys_changed"):
    rows = [r for k, v in groups.items() if k[1] == ss for r in v]
    print("  %-14s n=%3d 输入=%7.0f 命中=%7.0f 命中率=%5.1f%%"
          % (ss, len(rows), avg([r[0] for r in rows]), avg([r[1] for r in rows]), avg([r[2] for r in rows])))
