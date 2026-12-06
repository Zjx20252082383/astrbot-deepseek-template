# -*- coding: utf-8 -*-
"""GROUP_MSG_V6b：场景2 的群号是 9 位（900000001），原写死的 len==10 会把它自己拒掉。"""
from pathlib import Path
import shutil
import time
import py_compile

MAIN = Path(r"E:\Users\zjx\Desktop\deepseek接QQ小号\data\plugins\astrbot_plugin_shihai_behavior\main.py")
src = MAIN.read_text(encoding="utf-8")
if "GROUP_MSG_V6b" in src:
    print("已打过 V6b")
    raise SystemExit(0)

shutil.copy2(MAIN, MAIN.with_name(MAIN.name + "_bak_gmsg6b_" + time.strftime("%Y%m%d_%H%M%S")))

OLD1 = '''    if s.isdigit() and len(s) == 10 and s in (whitelist or {}):'''
NEW1 = '''    # QQ 群号 9 位（900000001）和 10 位（900000002）都有，只按"全数字 + 在名单里"判。GROUP_MSG_V6b
    if s.isdigit() and len(s) >= 6 and s in (whitelist or {}):'''
assert OLD1 in src, "长度判断锚点没找到"
src = src.replace(OLD1, NEW1, 1)

OLD2 = '''    err = ("我只能按十位群号发，别的写法我不猜——「%s」我没法确定是哪个群。'''
NEW2 = '''    err = ("我只能按群号发，别的写法我不猜——「%s」我没法确定是哪个群。'''
assert OLD2 in src, "文案锚点没找到"
src = src.replace(OLD2, NEW2, 1)

OLD3 = '''            group(string): 十位群号，原样抄数字（比如 900000001）。'''
NEW3 = '''            group(string): 群号，原样抄数字（9 位或 10 位，比如 900000001）。'''
assert OLD3 in src, "参数说明锚点没找到"
src = src.replace(OLD3, NEW3, 1)

MAIN.write_text(src, encoding="utf-8", newline="\n")
py_compile.compile(str(MAIN), doraise=True)
print("语法通过")
