# -*- coding: utf-8 -*-
"""重算成本：逐日明细求和，核对总量、笔数与日均口径。"""

from decimal import Decimal
from pathlib import Path

from openpyxl import load_workbook

XLSX = Path(r'E:\Users\zjx\Desktop\deepseek接QQ小号\tools\阿里云百炼账单_2026-11-01至11-11.xlsx')

wb = load_workbook(XLSX, data_only=True)
for name in wb.sheetnames:
    ws = wb[name]
    print('=== sheet', name, ws.dimensions)
    for row in ws.iter_rows(values_only=True):
        vals = [str(v) if v is not None else '' for v in row]
        if any(vals):
            print(' | '.join(vals))

ws = wb['按日明细']
rows = []
for row in ws.iter_rows(min_row=4, values_only=True):
    if row[0] and str(row[0]).startswith('2026-'):
        rows.append((str(row[0]), int(row[1]), Decimal(str(row[2]))))

print('=== 逐日求和')
total_n = sum(r[1] for r in rows)
total_amt = sum(r[2] for r in rows)
print('days', len(rows), 'start', rows[0][0], 'end', rows[-1][0])
print('total_n', total_n)
print('total_amt', total_amt)
for d, n, a in rows:
    print(d, n, a, 'avg_per_tx', (a / n).quantize(Decimal('0.000001')))

first = rows[0]
rest = rows[1:]
rest_n = sum(r[1] for r in rest)
rest_amt = sum(r[2] for r in rest)
print('excluding first day: n', rest_n, 'amt', rest_amt,
      'daily_avg', (rest_amt / len(rest)).quantize(Decimal('0.0001')),
      'per_tx', (rest_amt / rest_n).quantize(Decimal('0.000001')))
print('all days daily avg', (total_amt / len(rows)).quantize(Decimal('0.0001')))
print('monthly by rest', (rest_amt / len(rest) * 30).quantize(Decimal('0.1')))
print('monthly by all', (total_amt / len(rows) * 30).quantize(Decimal('0.1')))
print('share of first day', (first[2] / total_amt * 100).quantize(Decimal('0.01')))
print('median daily', sorted(r[2] for r in rest)[len(rest) // 2])
