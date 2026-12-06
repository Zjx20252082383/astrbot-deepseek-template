# -*- coding: utf-8 -*-
"""2026-11-21 /她看了啥 与 douyin_idea 素材自测。"""
import asyncio
import json
import re
import sys
import textwrap
import time
from pathlib import Path

PLUG = Path(r"E:\Users\zjx\Desktop\deepseek接QQ小号\data\plugins\astrbot_plugin_shihai_behavior")
MAIN = PLUG / "main.py"
DATA = Path(r"E:\Users\zjx\Desktop\deepseek接QQ小号\data\plugin_data")
WATCH = DATA / "shihai" / "douyin_watch.json"

src = MAIN.read_text(encoding="utf-8")
PASS, FAIL = 0, []


def check(name, cond, detail=""):
    global PASS
    if cond:
        PASS += 1
        print(f"  ✅ {name}")
    else:
        FAIL.append(name)
        print(f"  ❌ {name} {detail}")


print("T1 抓命令源码")
i = src.find("async def cmd_douyin_watch_log")
check("命令存在", i > 0)
j = src.find("\n    def ", i)
k = src.find("\n    async def ", i)
ends = [x for x in (j, k) if x > 0]
end = min(ends) if ends else len(src)
body = textwrap.dedent(src[i:end]).rstrip()
check("命令体非空", len(body) > 200)

ns = {
    "Path": Path, "json": json, "time": time, "re": re,
    "get_astrbot_plugin_data_path": lambda: str(DATA),
    "AstrMessageEvent": object,
    "logger": type("L", (), {"warning": staticmethod(lambda *a, **k: None)})(),
}


class E:
    def get_sender_id(self):
        return "10000001"

    def plain_result(self, t):
        return t


class S:
    owner_qid = "10000001"


exec(body, ns)
fn = ns["cmd_douyin_watch_log"]


async def run_cmd():
    obj = S()
    return [m async for m in fn(obj, E())]


out = asyncio.run(run_cmd())
print("T2 输出样例")
for m in out:
    print("  |", str(m).replace("\n", "\n  | ")[:900])
check("有输出", bool(out))
check("不是空账本占位", "账本里还空着" not in str(out))
check("含最近轮次标题", "最近" in str(out))

print("T3 非 owner 被拦")
class E2(E):
    def get_sender_id(self):
        return "999"


async def run_cmd2():
    obj = S()
    return [m async for m in fn(obj, E2())]


out2 = asyncio.run(run_cmd2())
check("非 owner 被拦", "只给鑫鑫看" in str(out2))

print("T4 douyin_idea 素材 picks（与 main.py 同逻辑）")
_picks = []
for _it in list(json.loads(WATCH.read_text(encoding="utf-8")).get("items") or [])[-3:]:
    for _t in list(_it.get("titles") or [])[:2]:
        _t = re.sub(r"\s+", " ", str(_t)).strip()
        if _t and _t not in _picks:
            _picks.append(_t[:36])
check("能挑出 1-6 条由头（实际只用前 4）", 1 <= len(_picks) <= 6, str(len(_picks)))
check("只用前 4 条", "_picks[:4]" in src)
for p in _picks:
    print("  ·", p)
check("main.py 里真的有这段", "你最近刷到过这些" in src)

print()
print(f"通过 {PASS} 项，失败 {len(FAIL)} 项")
sys.exit(0 if not FAIL else 1)
