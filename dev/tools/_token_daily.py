# -*- coding: utf-8 -*-
"""按日统计真实 token 与折算成本，用于与账单对账。

解析规则与 scripts/analyze_token_usage.py 完全一致（同一组正则、同一套单价），
只多做一件事：按日志行首的日期分组，给出逐日读数与日均。
单价（元/百万 token，百炼 deepseek-v4.1-flash 忙时）：
  未命中输入 2.0、缓存命中输入 0.04、输出 8.0
"""
import re
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LOG = ROOT / "data" / "logs" / "astrbot.log"

# 可选时间段过滤：python _token_daily.py 2026-11-16T07:52:43 2026-11-16T10:10:54
WIN_FROM = sys.argv[1].replace("T", " ") if len(sys.argv) > 2 else ""
WIN_TO = sys.argv[2].replace("T", " ") if len(sys.argv) > 2 else ""

P_OTHER = 2.0
P_CACHED = 0.04
P_OUT = 8.0

CD = re.compile(
    r"\[cache-diag\](?: boot=\S+ seq=\d+ ctxh=\S+ ctxprev=\S* ctx_msgs=\d+)? "
    r"in_other=(\d+) in_cached=(\d+) out=(\d+) hit=(\d+(?:\.\d+)?)%")
DATE = re.compile(r"^\[(\d{4}-\d{2}-\d{2}) (\d{2}:\d{2}:\d{2})\]")

daily = defaultdict(lambda: dict(n=0, other=0, cached=0, out=0))
missing_date = 0

for line in LOG.read_text(encoding="utf-8", errors="replace").splitlines():
    m = CD.search(line)
    if not m:
        continue
    d = DATE.match(line)
    if not d:
        missing_date += 1
        continue
    day = d.group(1)
    stamp = day + " " + d.group(2)
    if WIN_FROM and not (WIN_FROM <= stamp <= WIN_TO):
        continue
    r = daily[day]
    r["n"] += 1
    r["other"] += int(m.group(1))
    r["cached"] += int(m.group(2))
    r["out"] += int(m.group(3))

print("日期        调用  in_other   in_cached     out    成本(元)  单次均价(元)")
tot_cost = 0.0
tot_n = 0
for day in sorted(daily):
    r = daily[day]
    cost = (r["other"] * P_OTHER + r["cached"] * P_CACHED + r["out"] * P_OUT) / 1e6
    tot_cost += cost
    tot_n += r["n"]
    print(f"{day}  {r['n']:4d}  {r['other']:9d}  {r['cached']:9d}  {r['out']:6d}  "
          f"{cost:9.4f}  {cost / r['n']:10.6f}")

days = len(daily)
print()
print(f"覆盖 {days} 个日界、{tot_n} 次调用、合计 {tot_cost:.4f} 元")
print(f"日均 {tot_cost / days:.4f} 元；单次均价 {tot_cost / tot_n:.6f} 元")
print(f"未匹配到行首日期的调用 {missing_date} 条")
