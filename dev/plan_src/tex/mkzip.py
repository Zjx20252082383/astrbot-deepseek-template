# -*- coding: utf-8 -*-
import os, zipfile
BASE = r'E:\Users\zjx\Desktop\deepseek接QQ小号\docs\软创赛'
out = os.path.join(BASE, 'tex', 'shbuild.zip')
if os.path.exists(out):
    os.remove(out)
names = []
with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED) as z:
    for f in ('common.py', 'main.py', 'main.tex'):
        p = os.path.join(BASE, 'tex', f)
        z.write(p, 'sh/tex/' + f)
        names.append('tex/' + f)
    for d, ext in (('figs', '.png'), ('shots', '.jpg')):
        dd = os.path.join(BASE, d)
        for f in sorted(os.listdir(dd)):
            if f.lower().endswith(ext):
                z.write(os.path.join(dd, f), 'sh/' + d + '/' + f)
                names.append(d + '/' + f)
print('zip', out, os.path.getsize(out) / 1e6, 'MB', len(names), 'files')
