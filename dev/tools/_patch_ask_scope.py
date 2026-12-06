"""把「拿不准就先问一句」收窄成三条硬边界。

现状（12:35 实测追问）：她连"这句该发哪个群"都要先摆给鑫鑫看，
根因不是 send_group_msg（那条链路里没有任何人工闸门），是 system 里的
这句「拿不准就先问一句」被当成了通用免责条款。
"""

import io
import py_compile
import shutil
import time

MAIN = (r"E:\Users\zjx\Desktop\deepseek接QQ小号\data\plugins"
        r"\astrbot_plugin_shihai_behavior\main.py")
TS = time.strftime("%Y%m%d_%H%M")

OLD = ('                                   "私聊的内容也不能当成群聊。拿不准就先问一句，"'
       '\n                                   "别自己圆成一段完整的叙述。"')
NEW = ('                                   "私聊的内容也不能当成群聊；分不清就先按原样分别说，"'
       '\n                                   "别自己圆成一段完整的叙述。"'
       '\n                                   "执行上的决定你自己定——发不发、发哪个群、什么口吻，'
       '\n                                   "都由你按登记表挑；挑不出来就照清单重挑一遍，'
       '\n                                   "不要为了保险把这种执行细节丢回来问他。'
       '\n                                   "只有三种事必须问他：要花钱、要账号或验证码、'
       '\n                                   "要说到别人的隐私。"')

src = io.open(MAIN, encoding="utf-8").read()
n = src.count(OLD)
assert n == 1, "命中 %d 次，先看文件" % n
src = src.replace(OLD, NEW)
shutil.copy2(MAIN, MAIN[:-3] + ".bak_ask_gate_%s" % TS)
io.open(MAIN, "w", encoding="utf-8", newline="\n").write(src)
py_compile.compile(MAIN, doraise=True)
print("OK 已收窄请示边界，命中 1 次，编译通过")
