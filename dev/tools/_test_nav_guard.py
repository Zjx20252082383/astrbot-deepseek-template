"""nav_guard 与接线自测：编号纠正、同参数去重、探针挂到 pinned。"""

import io
import os
import sys

PLUG = (r"E:\Users\zjx\Desktop\deepseek接QQ小号\data\plugins"
        r"\astrbot_plugin_shihai_behavior")
sys.path.insert(0, PLUG)

from modules import nav_guard as nav  # noqa: E402

FAIL = []


def ck(name, got, want=True):
    if got != want:
        FAIL.append("%s：得到 %r，期望 %r" % (name, got, want))


# 1) 编号识别
ck("场景1 命中", bool(nav.stale_number("场景1")))
ck("软创赛实验场景2 命中", bool(nav.stale_number("软创赛实验场景2")))
ck("场景三 命中", bool(nav.stale_number("场景三")))
ck("正常群名不命中", nav.stale_number("软创赛2027"), "")
ck("家人群不命中", nav.stale_number("家人群"), "")
ck("群号不命中", nav.stale_number("900000001"), "")

# 2) 就地纠正文案
ck("teach 有空", "软创赛2027" in nav.teach("场景1", "软创赛2027"))
ck("teach 无则不写", nav.teach("", "家人群"), "")


# 3) 同参数去重：一轮内第二次相同参数回 True，换参数回 False，下一轮（新事件）重开
class Ev:
    pass


ev = Ev()
ck("第一次不拦", nav.repeat_args(ev, "", ""), False)
ck("第二次同参数拦", nav.repeat_args(ev, "", ""), True)
ck("换参数不拦", nav.repeat_args(ev, "软创赛", "软创赛2027"), False)
ck("同参数再来一次拦", nav.repeat_args(ev, "软创赛", "软创赛2027"), True)
ck("新一轮不拦", nav.repeat_args(Ev(), "", ""), False)

# 4) 接线断言
main = io.open(os.path.join(PLUG, "main.py"), encoding="utf-8").read()
tb = io.open(os.path.join(PLUG, "modules", "toolbox.py"), encoding="utf-8").read()
ck("main 导入 nav_guard", "nav_guard as nav_mod" in main)
ck("list 去重调用", "nav_mod.repeat_args(event, keyword, sc)" in main)
ck("名册纠正", "nav_mod.teach(nav_mod.stale_number(scene)" in main)
ck("发群回执纠正", "nav_mod.teach(nav_mod.stale_number(group)" in main)
ck("pinned 挂探针", "self._emit_probe(req, ts, tools, chars - saved)" in tb)
ck("探针落 sysdump", "sys_dump" in tb and "_emit_probe" in tb)

for f in FAIL:
    print("FAIL", f)
print("%d 项检查，%s" % (14, "全过" if not FAIL else "有失败"))
raise SystemExit(1 if FAIL else 0)
