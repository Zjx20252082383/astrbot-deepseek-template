# -*- coding: utf-8 -*-
"""统计 system_prompt 由哪些块拼成、各占多少字符（ast 静态分析，不执行代码）。

只统计长度 >= 40 的字符串常量，按所在函数归组——正好对应"每块一条规则"。
"""
import ast, os

FILES = [
    r"E:\Users\zjx\Desktop\deepseek接QQ小号\plugins\astrbot_plugin_shihai_behavior\dafeiyu_core.py",
    r"E:\Users\zjx\Desktop\deepseek接QQ小号\plugins\astrbot_plugin_shihai_behavior\main.py",
    r"E:\Users\zjx\Desktop\deepseek接QQ小号\plugins\astrbot_plugin_shihai_behavior\modules\toolbox.py",
]

for path in FILES:
    src = open(path, encoding="utf-8-sig").read()
    tree = ast.parse(src)
    print("\n===", os.path.basename(path), "===")
    for fn in ast.walk(tree):
        if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        total, pieces = 0, 0
        for node in ast.walk(fn):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                v = node.value
                if len(v) >= 40 and ("【" in v or "规则" in v or "工具" in v or "不要" in v):
                    total += len(v)
                    pieces += 1
        if total >= 100:
            print("%-32s %5d 字符（%d 段）" % (fn.name, total, pieces))
