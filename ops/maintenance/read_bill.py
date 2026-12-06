#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把百炼账单 xlsx 读出来并做日/月汇总。

    python scripts\\read_bill.py
"""
from __future__ import annotations

import sys
from pathlib import Path

import openpyxl

ROOT = Path(__file__).resolve().parent.parent.parent
BILL = ROOT / "tools" / "阿里云百炼账单_2026-11-01至11-11.xlsx"


def main() -> int:
    wb = openpyxl.load_workbook(BILL, data_only=True)

    print("=== 按日明细 ===")
    ws = wb["按日明细"]
    rows = list(ws.iter_rows(values_only=True))
    total = 0.0
    days = []
    for r in rows[3:]:
        if r[0] and str(r[0]).startswith("2026"):
            amt = float(r[2])
            total += amt
            days.append((str(r[0]), int(r[1]), amt, float(r[3]), int(r[6] or 0)))
            print("%s  笔数 %-5d 当日 %8.4f  单笔 %.6f  大额笔 %d"
                  % (str(r[0]), int(r[1]), amt, float(r[3]), int(r[6] or 0)))
    print("按日求和：%.4f 元，共 %d 天，日均 %.4f 元"
          % (total, len(days), total / max(1, len(days))))

    if days:
        first = days[0]
        rest = days[1:]
        rest_sum = sum(d[2] for d in rest)
        print("首日 %s = %.4f 元（%d 笔，占 %.1f%%）"
              % (first[0], first[2], first[1], 100.0 * first[2] / total))
        if rest:
            print("剔除首日：%.4f 元 / %d 天 = %.4f 元/天"
                  % (rest_sum, len(rest), rest_sum / len(rest)))
            print("中位数：%.4f 元/天"
                  % sorted(d[2] for d in rest)[len(rest) // 2])

    print()
    print("=== 数据质量与观察 ===")
    ws2 = wb["数据质量与观察"]
    for r in ws2.iter_rows(values_only=True):
        if any(c is not None for c in r):
            print("  ", " | ".join(str(c) for c in r if c is not None))
    return 0


if __name__ == "__main__":
    sys.exit(main())
