# -*- coding: utf-8 -*-
"""重算账单：xlsx（11-01 至 11-11）与 csv（11-16 导出）分别按日聚合。"""

import csv
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

XLSX = Path(r'E:\Users\zjx\Desktop\deepseek接QQ小号\tools\阿里云百炼账单_2026-11-01至11-11.xlsx')
CSV = Path(r'E:\Users\zjx\Desktop\deepseek接QQ小号\archive\personal\账单_20261116_1053.csv')


def dump_xlsx():
    from openpyxl import load_workbook
    wb = load_workbook(XLSX, data_only=True, read_only=True)
    print('sheets', wb.sheetnames)
    for ws in wb.worksheets:
        print('---', ws.title, ws.max_row, ws.max_column)
        for i, row in enumerate(ws.iter_rows(values_only=True)):
            if i < 3:
                print('   ', [str(v)[:40] if v is not None else '' for v in row])
            else:
                break
    wb.close()


def read_xlsx_rows():
    from openpyxl import load_workbook
    wb = load_workbook(XLSX, data_only=True, read_only=True)
    ws = wb.worksheets[0]
    rows = list(ws.iter_rows(values_only=True))
    wb.close()
    return rows


def dump_csv():
    text = CSV.read_text(encoding='utf-8-sig')
    rows = list(csv.reader(text.splitlines()))
    print('csv rows', len(rows))
    print('first', rows[1][1], rows[1][5], rows[1][6])
    print('last ', rows[-1][1], rows[-1][5], rows[-1][6])
    by_day = defaultdict(lambda: [0, Decimal('0')])
    for r in rows[1:]:
        day = r[1][:10]
        amt = Decimal(r[5])
        by_day[day][0] += 1
        by_day[day][1] += amt
    for day in sorted(by_day):
        n, s = by_day[day]
        print('csv', day, n, s)


if __name__ == '__main__':
    dump_xlsx()
    print('========')
    dump_csv()
