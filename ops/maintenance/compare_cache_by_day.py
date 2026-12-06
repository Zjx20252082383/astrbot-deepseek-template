#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""按日统计 [cache-diag] 的输入 token，用来看"方案 A 上线前后"的上下文规模差。

    python scripts\\compare_cache_by_day.py

只读日志，不推断。方案 A（逐字归档）在 2026-11-12 晚上线，
在此之前历史整段塞进上下文，之后原话落本地库、上下文只留窗口与检索片段。
"""
from __future__ import annotations

import re
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
LOG = ROOT / "data" / "logs" / "astrbot.log"

PAT = re.compile(
    r"\[([0-9]{4}-[0-9]{2}-[0-9]{2}) ([0-9]{2}:[0-9]{2}:[0-9]{2})\].*?"
    r"\[cache-diag\] in_other=(\d+) in_cached=(\d+) out=(\d+) hit=([0-9.]+)%"
)


def main() -> int:
    if not LOG.exists():
        print("日志不存在：%s" % LOG)
        return 1

    text = LOG.read_text(encoding="utf-8", errors="replace")
    rows = defaultdict(list)
    for m in PAT.finditer(text):
        day, ts, io, ic, ou, hit = m.groups()
        rows[day].append((ts, int(io), int(ic), int(ou), float(hit)))

    print("%-12s %5s %12s %12s %9s %12s" % ("日期", "条数", "输入均值", "命中均值", "命中率", "等效均值"))
    for day in sorted(rows):
        v = rows[day]
        n = len(v)
        tot_in = sum(x[1] + x[2] for x in v) / n
        tot_cached = sum(x[2] for x in v) / n
        tot_out = sum(x[3] for x in v) / n
        hit = sum(x[4] for x in v) / n
        # 等效 = 未命中 × 1.0 + 命中 × 0.2
        eff = sum(x[1] + 0.2 * x[2] for x in v) / n
        print("%-12s %5d %12.0f %12.0f %8.1f%% %12.0f"
              % (day, n, tot_in, tot_cached, hit, eff))

    print()
    days = sorted(rows)
    early = [x for d in days if d < "2026-11-12" for x in rows[d]]
    late = [x for d in days if d >= "2026-11-12" for x in rows[d]]
    if early and late:
        def agg(lst):
            n = len(lst)
            inp = sum(x[1] + x[2] for x in lst) / n
            eff = sum(x[1] + 0.2 * x[2] for x in lst) / n
            hit = sum(x[4] for x in lst) / n
            return inp, eff, hit
        ei, ee, eh = agg(early)
        li, le, lh = agg(late)
        print("方案 A 前（<11-12）%d 条：输入 %.0f token，命中率 %.1f%%，等效 %.0f" % (len(early), ei, eh, ee))
        print("方案 A 后（>=11-12）%d 条：输入 %.0f token，命中率 %.1f%%，等效 %.0f" % (len(late), li, lh, le))
        print("输入变化 %+.1f%%   命中率变化 %+.1f 个百分点   等效成本变化 %+.1f%%"
              % ((li - ei) / ei * 100, lh - eh, (le - ee) / ee * 100))
        print()
        print("注意：两侧窗口性质不同质，重启次数是混杂变量。")
        print("每次重启缓存清零，重启后第一条必然接近 0%，会把命中率均值拉下来。")
        print("论文 11.12.5 因此只报'输入规模'这个结构性事实，不报等效成本结论。")
        print("要给结论，需同一负载各跑满 3 天、期间不重启不改代码。")
    else:
        print("有一侧无样本，无法对比")
    return 0


if __name__ == "__main__":
    sys.exit(main())
