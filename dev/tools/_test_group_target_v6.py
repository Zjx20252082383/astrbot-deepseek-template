# -*- coding: utf-8 -*-
"""测 resolve_group_target（从 main.py 抽出来单独跑，不加载 astrbot）。"""
import re
import sys
from pathlib import Path

MAIN = Path(r"E:\Users\zjx\Desktop\deepseek接QQ小号\data\plugins\astrbot_plugin_shihai_behavior\main.py")
src = MAIN.read_text(encoding="utf-8")
start = src.index("def resolve_group_target(")
end = src.index("\ndef ", start + 10)
chunk = src[start:end]
ns = {"re": re}
exec(compile(chunk, "<extract>", "exec"), ns)
fn = ns["resolve_group_target"]

WL = {"900000002": "软创赛实验场景1",
      "900000001": "软创赛实验场景2",
      "900000003": "软创赛实验场景3"}
NAMES = {"900000001": "家人群", "900000002": "2027软创赛"}

CASES = [
    # (输入, 期望gid 或 None)
    ("900000001", "900000001"),
    (" 900000001 ", "900000001"),
    ("900000002", "900000002"),
    ("900000003", "900000003"),
    ("场景2", None),
    ("场景1", None),
    ("2", None),
    ("1", None),
    ("家人群", None),
    ("软创赛实验场景2", None),
    ("1132442205", None),
    ("90561314", None),
    ("", None),
]

fail = 0
for raw, want in CASES:
    gid, err = fn(raw, WL, NAMES)
    ok = (gid == (want or ""))
    if not ok:
        fail += 1
    print(("通过 " if ok else "失败 ") + "输入=%-18r 得到 gid=%-12r" % (raw, gid))
    if err and want is None and ("900000001" not in err):
        fail += 1
        print("     错误文案里没有对照表！")

print("\n失败数:", fail)
# 抽一眼错误文案长什么样
_, e = fn("家人群", WL, NAMES)
print("\n--- 填“家人群”时会回她 ---")
print(e)
sys.exit(1 if fail else 0)
