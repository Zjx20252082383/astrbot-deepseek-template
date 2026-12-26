# -*- coding: utf-8 -*-
"""生成 LaTeX 主文件：tex 版 ch1/ch2/ch45 + v2 版 ch2b/ch3/ch4（tex 目录缺后三章）。
"""
import os, shutil, sys

HERE = os.path.dirname(os.path.abspath(__file__))
BASE = os.path.dirname(HERE)
sys.path.insert(0, HERE)

for name in ('ch2b.py', 'ch3.py', 'ch4.py'):
    src = os.path.join(BASE, 'v2', name)
    dst = os.path.join(HERE, name)
    shutil.copy2(src, dst)
    print('sync', name)

import common, ch1, ch2, ch2b, ch3, ch4, ch45

common.finalize()
