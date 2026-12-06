"""一次性核对：前缀指纹是否每轮都在变（变了就整段历史全价重付）。"""

import re

LOG = r"data\logs\astrbot.log"
TS = re.compile(r"^\[(\d{4}-\d{2}-\d{2}) ")
H = re.compile(r"ctxh=(\w+) ctxprev=(\w+)")
S = re.compile(r"sys_chars=(\d+) sys_cn=(\d+)")
T = re.compile(r"tool_chars=(\d+) tool_cn=(\d+)")

same = diff = 0
rows = []
for line in open(LOG, encoding="utf-8", errors="ignore"):
    if "[diag] ts=" not in line or "ctxh=" not in line:
        continue
    m = H.search(line)
    s = S.search(line)
    t = T.search(line)
    if not (m and s and t):
        continue
    h, p = m.group(1), m.group(2)
    if p:
        if h == p:
            same += 1
        else:
            diff += 1
            rows.append((line[1:17], int(s.group(1)) + int(t.group(1))))
print("前缀一致 %d 轮 / 不一致 %d 轮" % (same, diff))
for ts, chars in rows[-8:]:
    print("  错位轮", ts, "sys+tool 字符", chars)
