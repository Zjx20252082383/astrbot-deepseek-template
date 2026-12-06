"""sysh / ctxheadh 归因：按 sysh 簇分组，看历史头稳不稳、是否按分钟变。"""

import collections
import io
import re

LOG = r"E:\Users\zjx\Desktop\deepseek接QQ小号\data\logs\astrbot.log"
BODY = re.compile(r"sysh=(\w+) syslen=(\d+) toolsh=(\w+) tooln=(\d+) "
                  r"ctxheadh=(\w+) ctxn=(\d+)")

rows = []
for line in io.open(LOG, encoding="utf-8", errors="ignore"):
    m = BODY.search(line)
    if not m:
        continue
    t = line[1:20] if line.startswith("[") else "?"
    sysh, sl, tsh, tn, ch, cn = m.groups()
    rows.append(dict(t=t, sysh=sysh, sl=int(sl), tn=int(tn), ch=ch, cn=int(cn)))

print("探针行数 %d，首 %s → 末 %s" % (len(rows), rows[0]["t"], rows[-1]["t"]))

by = collections.OrderedDict()
for r in rows:
    by.setdefault(r["sysh"], []).append(r)

print("\n每个 sysh 簇（同一份 system）：")
for sysh, rs in sorted(by.items(), key=lambda kv: -len(kv[1])):
    heads = {r["ch"] for r in rs}
    print("  %s 轮次=%-3d syslen=%-5d 历史头不同值=%-2d ctxn %d→%d  %s – %s"
          % (sysh, len(rs), rs[0]["sl"], len(heads), min(r["cn"] for r in rs),
             max(r["cn"] for r in rs), rs[0]["t"][11:], rs[-1]["t"][11:]))

cross = cross_chg = same_chg = 0
for a, b in zip(rows, rows[1:]):
    same_minute = a["t"][11:16] == b["t"][11:16]
    if not same_minute:
        cross += 1
        if a["sysh"] != b["sysh"]:
            cross_chg += 1
    elif a["sysh"] != b["sysh"]:
        same_chg += 1

print("\n跨分钟 %d 次，其中 sysh 变 %d 次；同分钟内 sysh 变 %d 次"
      % (cross, cross_chg, same_chg))
