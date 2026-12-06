# -*- coding: utf-8 -*-
"""按余额勾稽重算 11-11 之后的成本，并折算分时速率。"""

import csv
from datetime import datetime
from decimal import Decimal
from pathlib import Path

CSV = Path(r'E:\Users\zjx\Desktop\deepseek接QQ小号\archive\personal\账单_20261116_1053.csv')
rows = list(csv.reader(CSV.read_text(encoding='utf-8-sig').splitlines()))[1:]

def ts(s):
    return datetime.strptime(s.strip(), '%Y-%m-%d %H:%M:%S')

first = rows[0]
last = rows[-1]
t0 = ts(first[1])
t1 = ts(last[1])
bal_first = Decimal(first[6])
bal_last = Decimal(last[6])
amt_sum = sum(Decimal(r[5]) for r in rows)

print('csv window', first[1], '->', last[1])
print('rows', len(rows))
print('sum amount', amt_sum.quantize(Decimal('0.0000001')))
print('balance first(before)', (bal_first - Decimal(first[5])).quantize(Decimal('0.0000001')))
print('balance last', bal_last)
print('balance check', ((bal_first - Decimal(first[5])) - amt_sum).quantize(Decimal('0.0000001')), 'vs', bal_last)
hours = (t1 - t0).total_seconds() / 3600
print('hours', round(hours, 3), 'per hour', (amt_sum / Decimal(hours)).quantize(Decimal('0.0001')),
      'per day', (amt_sum / Decimal(hours) * 24).quantize(Decimal('0.01')))
print('per tx', (amt_sum / len(rows)).quantize(Decimal('0.000001')))

# 11-11 末笔余额 243.1412 与 11-16 首笔前余额的差额
prev_end = Decimal('243.1412174809')
prev_end_ts = ts('2026-11-11 15:19:58')
start_bal = bal_first - Decimal(first[5])
delta = prev_end - start_bal
gap_days = (t0 - prev_end_ts).total_seconds() / 86400
print('gap from 11-11 15:19:58 to 11-16 07:52:43 days', round(gap_days, 3))
print('delta', delta.quantize(Decimal('0.0000001')),
      'per day', (delta / Decimal(gap_days)).quantize(Decimal('0.001')),
      'per hour', (delta / Decimal(gap_days) / 24).quantize(Decimal('0.0001')))
