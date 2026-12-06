# -*- coding: utf-8 -*-
import io, re, sys, os
sys.stdout.reconfigure(encoding='utf-8')
os.chdir(os.path.dirname(os.path.abspath(__file__)))
for f in ['ch1.py', 'ch2.py', 'ch2b.py', 'ch3.py', 'ch4.py', 'ch45.py']:
    s = io.open(f, encoding='utf-8').read()
    hits = [m.group(0) for m in re.finditer(r'doc\.\w+', s)]
    bl = len(re.findall(r'bullet_list\(', s))
    print(f, 'doc.*:', set(hits), 'bullet_list:', bl)
# 扫描非常用字符
CH = set()
for f in ['ch1.py', 'ch2.py', 'ch2b.py', 'ch3.py', 'ch4.py', 'ch45.py']:
    s = io.open(f, encoding='utf-8').read()
    for q in re.findall(r"'([^']*)'", s):
        for c in q:
            if ord(c) > 127:
                CH.add(c)
odd = sorted(c for c in CH if not (0x4E00 <= ord(c) <= 0x9FFF) and c not in '，。、；：？！“”‘’（）〈〉《》【】…—·￥　')
print('ODD:', ''.join(odd))
print([(c, hex(ord(c))) for c in odd])
