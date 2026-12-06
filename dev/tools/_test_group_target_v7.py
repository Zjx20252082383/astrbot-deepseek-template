# -*- coding: utf-8 -*-
"""测 V7 的 resolve_group_target（群名或群号）。"""
import re
import sys
from pathlib import Path

MAIN = Path(r"E:\Users\zjx\Desktop\deepseek接QQ小号\data\plugins\astrbot_plugin_shihai_behavior\main.py")
src = MAIN.read_text(encoding="utf-8")
start = src.index("def resolve_group_target(")
end = src.index("\ndef ", start + 10)
ns = {"re": re}
exec(compile(src[start:end], "<extract>", "exec"), ns)
fn = ns["resolve_group_target"]

WL = {"900000002": "软创赛实验场景1",
      "900000001": "软创赛实验场景2",
      "900000003": "场景3"}

CASES = [
    ("900000001", "900000001"),
    ("软创赛实验场景2", "900000001"),
    (" 软创赛实验场景2 ", "900000001"),
    ("900000002", "900000002"),
    ("软创赛实验场景1", "900000002"),
    ("场景3", "900000003"),
    ("900000003", "900000003"),
    ("场景2", None),
    ("场景1", None),
    ("2", None),
    ("家人群", None),
    ("软创赛实验场景", None),
    ("1132442205", None),
    ("", None),
]

fail = 0
for raw, want in CASES:
    gid, err = fn(raw, WL, None)
    ok = (gid == (want or ""))
    fail += 0 if ok else 1
    print(("通过 " if ok else "失败 ") + "%-22r → %r" % (raw, gid))
    if want is None and ("900000001" not in err or "900000003" not in err):
        fail += 1
        print("     错误文案没给全三个群")

print("\n失败数:", fail)
_, e = fn("场景2", WL, None)
print("\n--- 她填“场景2”会看到 ---")
print(e)
sys.exit(1 if fail else 0)
