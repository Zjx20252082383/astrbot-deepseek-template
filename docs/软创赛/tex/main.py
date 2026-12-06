# -*- coding: utf-8 -*-
import os, sys, shutil

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(os.path.dirname(HERE), 'v2')
sys.path.insert(0, HERE)
os.chdir(HERE)

for f in ('ch1.py', 'ch2.py', 'ch2b.py', 'ch3.py', 'ch4.py', 'ch45.py'):
    shutil.copy2(os.path.join(SRC, f), os.path.join(HERE, f))

import common
import ch1
import ch2
import ch2b
import ch3
import ch4
import ch45

common.finalize()
