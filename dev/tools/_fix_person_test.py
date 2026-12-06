# -*- coding: utf-8 -*-
from pathlib import Path

f = Path(r"E:\Users\zjx\Desktop\deepseek接QQ小号\tools\_test_person_group_tools.py")
t = f.read_text(encoding="utf-8")

pairs = [
    ("class FakeSelf:\n    \"\"\"只有 post_douyin 用得到的那几个口。\"\"\"\n\n    def __init__(self, tmp):\n        self.tmp = tmp",
     "class FakeSelf(M.ShihaiBehaviorPlugin):\n    def __init__(self, tmp):\n        self.tmp = tmp\n        self.owner_qid = \"10000001\""),
]
for old, new in pairs:
    if t.count(old) != 1:
        print("未命中:", old[:40])
        continue
    t = t.replace(old, new)

old_run = """    old = M.__file__
    M.__file__ = str(plug / \"main.py\")
    try:
        return fn(tmp, FakeSelf(tmp))
    finally:
        M.__file__ = old"""
new_run = """    from astrbot_plugin_shihai_behavior import dafeiyu_core as dc
    old, old_dc = M.__file__, dc.__file__
    M.__file__ = str(plug / \"main.py\")
    dc.__file__ = str(plug / \"dafeiyu_core.py\")
    try:
        return fn(tmp, FakeSelf(tmp))
    finally:
        M.__file__, dc.__file__ = old, old_dc"""
if t.count(old_run) == 1:
    t = t.replace(old_run, new_run)
else:
    print("run 未命中")

f.write_text(t, encoding="utf-8")
print("done")
