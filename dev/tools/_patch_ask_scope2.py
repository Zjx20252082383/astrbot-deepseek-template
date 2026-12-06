"""把「拿不准就先问一句」收窄成三条硬边界（第二版，转义已修）。"""

import glob
import io
import os
import py_compile
import shutil
import time

MAIN = (r"E:\Users\zjx\Desktop\deepseek接QQ小号\data\plugins"
        r"\astrbot_plugin_shihai_behavior\main.py")
TS = time.strftime("%Y%m%d_%H%M")

bak = sorted(glob.glob(MAIN[:-3] + ".bak_ask_gate_*.py"))[-1]
shutil.copy2(bak, MAIN)
print("已用备份恢复：", os.path.basename(bak))
py_compile.compile(MAIN, doraise=True)

OLD = ('                                   "私聊的内容也不能当成群聊。拿不准就先问一句，"'
       '\n                                   "别自己圆成一段完整的叙述。"')

NEW = "\n".join([
    '                                   "私聊的内容也不能当成群聊；分不清就按原样分开说，"',
    '                                   "别自己圆成一段完整的叙述。"',
    '                                   "执行上的决定你自己定——发不发、发哪个群、'
    '什么口吻，"',
    '                                   "都由你按登记表挑；挑不出来就照清单重挑一遍，"',
    '                                   "不要为了保险把这种执行细节丢回来问他。"',
    '                                   "只有三种事必须问他：要花钱、要账号或验证码、"',
    '                                   "要说到别人的隐私。"',
])

src = io.open(MAIN, encoding="utf-8").read()
n = src.count(OLD)
assert n == 1, "命中 %d 次，先看文件" % n
src = src.replace(OLD, NEW)
shutil.copy2(MAIN, MAIN[:-3] + ".bak_ask_gate2_%s" % TS)
io.open(MAIN, "w", encoding="utf-8", newline="\n").write(src)
py_compile.compile(MAIN, doraise=True)
print("OK 已收窄请示边界，命中 1 次，编译通过")
