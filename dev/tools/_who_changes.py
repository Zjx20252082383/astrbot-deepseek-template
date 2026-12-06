"""谁在每轮变：system / 工具块 / 历史头部，三者的指纹变化率。"""

import os
import re
from collections import defaultdict

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
LOG = os.path.join(ROOT, "data", "logs", "astrbot.log")

R = re.compile(r"\[cache-probe\] sysh=(\w+) syslen=(\d+) toolsh=(\w+) tooln=(\d+) "
               r"ctxheadh=(\w+) ctxn=(\d+)")

seq = []
for line in open(LOG, encoding="utf-8", errors="ignore"):
    m = R.search(line)
    if m:
        seq.append((line[1:17], m.group(1), int(m.group(2)), m.group(3), int(m.group(4)),
                    m.group(5), int(m.group(6))))

print("cache-probe 样本 %d 轮（%s → %s）" % (len(seq), seq[0][0], seq[-1][0]) if seq else "无样本")
if not seq:
    raise SystemExit

for i in range(1, len(seq)):
    pass

chg = defaultdict(int)
for i in range(1, len(seq)):
    a, b = seq[i - 1], seq[i]
    if a[0][:10] != b[0][:10]:
        continue
    if a[1] != b[1]:
        chg["system"] += 1
    if a[3] != b[3]:
        chg["tools"] += 1
    if a[5] != b[5]:
        chg["ctx头"] += 1
    chg["对比"] += 1
print("变化率：system %.0f%%｜工具块 %.0f%%｜历史头部 %.0f%%（样本 %d）"
      % (100.0 * chg["system"] / chg["对比"], 100.0 * chg["tools"] / chg["对比"],
         100.0 * chg["ctx头"] / chg["对比"], chg["对比"]))

lens = sorted(set(x[2] for x in seq))
print("system 长度集合：", lens[:6], "共 %d 种" % len(lens))
tn = sorted(set(x[4] for x in seq))
print("tooln 取值：", tn)
