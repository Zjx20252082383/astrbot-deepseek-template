# -*- coding: utf-8 -*-
from pathlib import Path

f = Path(r"E:\Users\zjx\Desktop\deepseek接QQ小号\tools\_test_person_group_tools.py")
t = f.read_text(encoding="utf-8")

old = ("class FakeSelf:\n"
       "    def __init__(self, tmp):\n"
       "        self.tmp = tmp\n"
       "        self.config = {")
new = ("class FakeSelf(M.ShihaiBehaviorPlugin):\n"
       "    def __init__(self, tmp):\n"
       "        self.tmp = tmp\n"
       "        self.owner_qid = \"10000001\"\n"
       "        self.config = {")
print("命中", t.count(old))
if t.count(old) == 1:
    t = t.replace(old, new)
    f.write_text(t, encoding="utf-8")
    print("ok")
else:
    i = t.find("class FakeSelf")
    print(repr(t[i:i + 200]))
