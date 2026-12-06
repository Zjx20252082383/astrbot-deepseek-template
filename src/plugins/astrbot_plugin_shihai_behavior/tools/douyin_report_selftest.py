"""抖音汇报自测：一轮一条、自带主语和时间、≤100 字、打上 proactive-report。

2026-12-03 鑫鑫定的规矩：
  1. 汇报拆条，一轮一条，每条 ≤100 字，主语是"我"，时间在句首；
  2. 搜索词读结构化事实（rounds.keyword），另开只读工具 douyin_my_day；
  3. 主动汇报归档时标 kind=proactive-report，回读才知道"这是我自己发的日报"。

跑法：python tools/douyin_report_selftest.py
"""

from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
PLUGIN = HERE.parent
sys.path.insert(0, str(PLUGIN))

from modules import douyin_watch as dw  # noqa: E402

FAIL = 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global FAIL
    print(("  [PASS] " if cond else "  [FAIL] ") + name + (f"  << {detail}" if detail else ""))
    if not cond:
        FAIL += 1


# ---------- 造一个只有必要属性的对象 ----------

def make_obj(state_path: Path) -> dw.DouyinWatch:
    obj = dw.DouyinWatch.__new__(dw.DouyinWatch)
    obj.sender = _Sender()
    obj._load_state = lambda: json.loads(Path(state_path).read_text(encoding="utf-8"))
    obj._save_state = lambda st: Path(state_path).write_text(
        json.dumps(st, ensure_ascii=False), encoding="utf-8")
    return obj


class _Sender:
    def __init__(self):
        self.calls = []

    async def send(self, text, gap_range=(0.8, 1.5), single=False, kind=""):
        self.calls.append({"text": text, "single": single, "kind": kind})
        return True


ROUNDS = [
    {"at": 0, "kind": "feed", "keyword": "",
     "titles": ["40分钟，从定位、内容到流量、变现，讲清做自媒体的全流程 #自媒体"],
     "act": "none", "thought": ""},
    {"at": 0, "kind": "search", "keyword": "情侣日常甜",
     "titles": ["「随机游走下的重逢」:走散的人，还能再相见吗？"],
     "act": "none", "thought": "走散这件事我好像有画面"},
    {"at": 0, "kind": "search", "keyword": "情侣日常vlog",
     "titles": ["《王血重燃》p34 「本作品使用LibTV制作」昂热的茶"],
     "act": "comment", "thought": ""},
]


def main() -> int:
    now = time.time()
    rounds = [dict(r, at=int(now) - (len(ROUNDS) - i) * 600) for i, r in enumerate(ROUNDS)]

    tmp = Path(tempfile.mkdtemp(prefix="dyreport_")) / "douyin_watch.json"
    tmp.write_text(json.dumps({"rounds": rounds}, ensure_ascii=False), encoding="utf-8")
    dw.STATE_FILE = tmp
    obj = make_obj(tmp)

    print("R1 每条汇报自成一句：主语 + 时间 + 关键词 + 看到了什么")
    lines = [obj._round_line(r) for r in rounds]
    check("三条都在", len([x for x in lines if x]) == 3, str(len(lines)))
    check("都以「我 HH:MM」开头", all(x.startswith("我 ") for x in lines), lines[0][:12])
    check("搜索那条带搜索词", "情侣日常甜" in lines[1], lines[1])
    check("推荐页那条说「刷了推荐页」", "刷了推荐页" in lines[0], lines[0])
    check("每条 ≤100 字", all(len(x) <= 100 for x in lines),
          str([len(x) for x in lines]))
    print("  变量：" + " | ".join(lines) + "\n")

    print("R2 心里话：放得下就并进同一条，放不下就不挤")
    short = dict(rounds[1], thought="走散这件事我好像有画面")
    long_thought = dict(rounds[1], thought="很长的想法" * 20)
    a = obj._round_line(short)
    b = obj._round_line(long_thought)
    check("短想法被带进汇报", "心里想：" in a, a)
    check("长想法不撑破 100 字", len(b) <= 100, str(len(b)))
    check("长想法不撑破时也不丢事实", "情侣日常甜" in b, b[:40])

    print("R3 一条一轮地发，并且打上 proactive-report")
    asyncio.run(obj._daily_report())
    calls = obj.sender.calls
    check("发了 3 条（3 轮）", len(calls) == 3, str(len(calls)))
    check("每条都是 single 整条发", all(c["single"] for c in calls), str(calls[:1]))
    check("每条都带 kind=proactive-report",
          all(c["kind"] == "proactive-report" for c in calls),
          str([c["kind"] for c in calls]))
    check("发完记下今天已汇报",
          json.loads(tmp.read_text(encoding="utf-8")).get("last_report_day") != None,
          "last_report_day 没写")
    print("  变量：" + " / ".join(c["text"][:24] for c in calls) + "\n")

    print("R4 只读工具读的是结构化事实，不是被切过的文本")
    rows = dw.my_day("", 20)
    check("今天的轮次都读得到", len(rows) == 3, str(len(rows)))
    check("关键词是字段，不是句子", rows[1].get("keyword") == "情侣日常甜",
          str(rows[1].get("keyword")))
    check("想法也读得到", bool(rows[1].get("thought")), str(rows[1].get("thought")))
    check("按时间正序", rows[0]["at"] <= rows[1]["at"] <= rows[2]["at"], "")
    other = dw.my_day("2000-01-01", 20)
    check("换一天就查不到（不会串日）", other == [], str(len(other)))
    print("  变量：" + json.dumps(rows[1], ensure_ascii=False)[:120] + "\n")

    print("=" * 60)
    if FAIL:
        print(f"失败 {FAIL} 项")
        return 1
    print("全部通过。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
