# -*- coding: utf-8 -*-
import io, re, sys
sys.stdout.reconfigure(encoding='utf-8')
for f in ['ch1.py', 'ch2.py', 'ch2b.py', 'ch3.py', 'ch4.py', 'ch45.py']:
    s = io.open(f, encoding='utf-8').read()
    print('=====', f)
    for m in re.findall(r"h\('([^']*)', (\d)\)", s):
        print('  H%s %s' % (m[1], m[0]))
    for m in re.finditer(r"formula\('([^']*)'", s):
        print('  F', m.group(1))
    for m in re.finditer(r"bullet_list", s):
        print('  B at', m.start())
