# -*- coding: utf-8 -*-
"""用真实的 FEED_JSON 跑一遍 draw.py 的三段拼装逻辑（ast 抽真源码，不另抄）。

用法：
    python scripts/douyin_post/douyin_browse.py feed --rounds 2 --no-look > %TEMP%\\feed_fixture.txt
    python scripts/douyin_post/test_feed_render.py [夹具路径]
"""
import ast
import json
import pathlib
import re
import sys
import tempfile

DRAW = pathlib.Path(r"E:\Users\zjx\Desktop\deepseek接QQ小号"
                    r"\data\plugins\astrbot_plugin_shihai_behavior\draw.py")
FIXTURE = (pathlib.Path(sys.argv[1]) if len(sys.argv) > 1
           else pathlib.Path(tempfile.gettempdir()) / "feed_fixture.txt")

src = DRAW.read_text(encoding="utf-8")
tree = ast.parse(src)

want = {"_UI_NOISE", "_digest_look", "_cards_block", "_screen_lines"}
nodes = []
for cls in [n for n in tree.body if isinstance(n, ast.ClassDef)]:
    for b in cls.body:
        name = getattr(b, "name", None) or getattr(getattr(b, "targets", [None])[0], "id", None)
        if name in want:
            nodes.append(b)
missing = want - {getattr(n, "name", None) or n.targets[0].id for n in nodes}
if missing:
    print("FAIL 缺节点", missing)
    sys.exit(1)

ns = {"re": re, "json": json}
exec(compile(ast.Module(body=nodes, type_ignores=[]), str(DRAW), "exec"), ns)


class Stub:
    _UI_NOISE = ns["_UI_NOISE"]
    _digest_look = ns["_digest_look"]
    _cards_block = ns["_cards_block"]
    _screen_lines = ns["_screen_lines"]


payload = ""
for ln in FIXTURE.read_text(encoding="utf-8", errors="ignore").splitlines():
    if ln.startswith("FEED_JSON:"):
        payload = ln[len("FEED_JSON:"):]
if not payload:
    print("FAIL 夹具里没有 FEED_JSON")
    sys.exit(1)
items = json.loads(payload)

stub = Stub()
lines = [f"刷了 {len(items)} 屏："]
for it in items:
    lines.extend(stub._screen_lines(it))
text = "\n".join(lines)
print(text)
print()

fail = 0
pairs = [ln for ln in lines if "｜" in ln and ln.strip().startswith("·")]
ids_by_round = [set(i["ids"]) for i in items]
# 只查「画面补充」那一段：标题里出现 #抖音精选 是创作者的话题标签，属于正文，
# 不能因为它含「抖音精选」就判失败。
supp = [ln for ln in lines if ln.startswith("画面补充")]
ui_in_supp = [k for k in ("充钻石", "Q搜索", "公开课", "放映厅") if any(k in s for s in supp)]
checks = [
    ("成对条目≥6", len(pairs) >= 6),
    ("两屏 id 无重叠", not (ids_by_round[0] & ids_by_round[1])),
    ("画面补充里没有界面词", not ui_in_supp),
    ("每屏都标了标题｜id", all("标题｜id" in "".join(stub._cards_block(i)) for i in items)),
]
for name, ok in checks:
    print(("PASS" if ok else "FAIL"), name)
    fail += 0 if ok else 1
print("ALL_PASS" if not fail else f"FAILED={fail}")
sys.exit(0 if not fail else 2)
