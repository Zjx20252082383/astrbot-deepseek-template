# -*- coding: utf-8 -*-
"""探查账单文件结构：列名、行数、前几行样例。"""

import csv
import sys
from pathlib import Path

P = Path(r'E:\Users\zjx\Desktop\deepseek接QQ小号\archive\personal\账单_20261116_1053.csv')

raw = P.read_bytes()
print('bytes', len(raw))
for enc in ('utf-8-sig', 'utf-8', 'gbk', 'gb18030'):
    try:
        text = raw.decode(enc)
    except UnicodeDecodeError:
        continue
    print('decoded with', enc)
    break

lines = text.splitlines()
print('lines', len(lines))
for i, line in enumerate(lines[:6]):
    print(i, line[:400])

rows = list(csv.reader(lines))
print('cols in header', len(rows[0]))
print(rows[0])
print('sample row', rows[1] if len(rows) > 1 else None)
