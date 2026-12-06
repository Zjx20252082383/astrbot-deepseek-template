# -*- coding: utf-8 -*-
"""从备份恢复 main.py（terse 块插入时误把 if 体删空，IndentationError）。"""
import shutil, os, glob

P = r"E:\Users\zjx\Desktop\deepseek接QQ小号\plugins\astrbot_plugin_shihai_behavior\main.py"
baks = sorted(glob.glob(P + ".bak_merge_*"))
print("可用备份:", [os.path.basename(b) for b in baks])
assert baks, "没有备份"
shutil.copy2(baks[-1], P)
import py_compile
py_compile.compile(P, doraise=True)
print("已从", os.path.basename(baks[-1]), "恢复，语法 OK")
