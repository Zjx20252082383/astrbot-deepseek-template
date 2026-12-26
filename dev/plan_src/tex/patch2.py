# -*- coding: utf-8 -*-
"""把三处 shot_grid 调用替换为整图拼版 pic 调用。
"""
import io, os, re

BASE = os.path.dirname(os.path.abspath(__file__))
f = os.path.join(BASE, 'ch2.py')
s = io.open(f, encoding='utf-8').read()

blocks = re.findall(r"shot_grid\(\[.*?\], '([^']*)'\)", s, re.S)
print('found', len(blocks))

outs = [('m_g1.png', 14.2), ('m_g2.png', 14.2), ('m_g3.png', 14.2)]
for cap, (fn, w) in zip(blocks, outs):
    s = re.sub(r"shot_grid\(\[.*?\], '" + re.escape(cap) + r"'\)",
               "pic('%s', %s, '%s', folder=SHOT)" % (fn, w, cap), s, count=1, flags=re.S)

io.open(f, 'w', encoding='utf-8').write(s)
print('replaced', s.count('m_g'))
