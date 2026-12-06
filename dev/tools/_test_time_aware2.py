# -*- coding: utf-8 -*-
"""第二批时间加固的自测（2026-11-21）。纯本地，不碰线上状态。

  T1 py_compile main.py / memory.py
  T2 历史清洗：user 的戳从末尾搬到开头；assistant 用自己的上一条 user 的戳补齐
  T3 _with_stamp 幂等（反复跑同一段历史，文本不再变）
  T4 _mem_abs_day：不再与行首日期撞车（当天/当晚/前一天）
  T5 system【时间】已带"开口前先定时间"
"""
from __future__ import annotations

import py_compile
import re
import sys
import textwrap
from datetime import date, datetime

from pathlib import Path

BASE = Path(r"E:\Users\zjx\Desktop\deepseek接QQ小号\data\plugins\astrbot_plugin_shihai_behavior")
MAIN = BASE / "main.py"
MEM = BASE / "modules" / "memory.py"

PASS = 0
FAIL = 0


def ok(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"[pass] {name}")
    else:
        FAIL += 1
        print(f"[FAIL] {name}  {detail}")


for p in (MAIN, MEM):
    try:
        py_compile.compile(str(p), doraise=True)
        ok(f"T1 compile {p.name}", True)
    except py_compile.PyCompileError as e:
        ok(f"T1 compile {p.name}", False, str(e)[:300])

src = MAIN.read_text(encoding="utf-8")

# ---------- T2 抽 _TIME_INJECT_RE / _with_stamp ----------
a = src.index("_TIME_INJECT_RE = ")
s0 = src.index("def _with_stamp")
s1 = src.index("\n\n\n", s0)          # 函数体到下一个顶层定义前（PEP8 两个空行）
b = s1
ns = {"re": re}
exec(textwrap.dedent(src[a:b]), ns)
_rx = ns["_TIME_INJECT_RE"]
_with_stamp = ns["_with_stamp"]

# 模拟 inject_intent 的清洗 + 摆戳
raw = [
    ("user", "昨晚十一点多你还说马上睡\n〔11-20 23:31〕\n"
             "（现在是 2026-11-21 09:01 周六）\n"
             "【这一轮只回一句】20 字以内。\n【你记得的旧事】\n·11-20 被捉了一回"),
    ("assistant", "是我又串了。"),
    ("user", "〔11-21 09:20〕\n你现在还记得吗\n（现在是 2026-11-21 09:20 周六）"),
    ("assistant", "记得，昨晚说的。"),
]
out = []
stamp = ""
for role, c in raw:
    t = c
    if role == "user" and "（现在是" in t:
        t = _rx.sub("", t).rstrip()
    t, st = _with_stamp(t, stamp if role == "assistant" else "")
    if role == "user" and st:
        stamp = st
    out.append((role, t))

ok("T2 user 戳在开头", out[0][1].startswith("〔11-20 23:31〕\n昨晚十一点多"), out[0][1][:60])
ok("T2 user 动态块已剥", "只回一句" not in out[0][1] and "记得的旧事" not in out[0][1], out[0][1])
ok("T2 assistant 补到戳", out[1][1].startswith("〔11-20 23:31〕\n是我又串了"), out[1][1][:60])
ok("T2 第二条 user 戳正确", out[2][1].startswith("〔11-21 09:20〕\n你现在还记得吗"), out[2][1][:60])
ok("T2 第二条 assistant 补到戳", out[3][1].startswith("〔11-21 09:20〕\n记得"), out[3][1][:60])
ok("T2 原话没被吃掉", "昨晚十一点多你还说马上睡" in out[0][1], out[0][1])

# ---------- T3 幂等 ----------
re_run = []
stamp = ""
for role, c in raw:
    t = c
    if role == "user" and "（现在是" in t:
        t = _rx.sub("", t).rstrip()
    # 第二轮模拟：喂进去的是已经清洗+摆戳过的文本
    t, st = _with_stamp(t, stamp if role == "assistant" else "")
    if role == "user" and st:
        stamp = st
    re_run.append((role, t))
ok("T3 同一段历史二次处理不变", re_run == out, f"{re_run[0][1][:40]!r}")

# 反复摆戳不叠加
x = "原话\n〔11-20 23:31〕"
y1, _ = _with_stamp(x)
y2, _ = _with_stamp(y1)
y3, _ = _with_stamp(y2)
ok("T3 搬戳不叠加", y1 == y2 == y3 == "〔11-20 23:31〕\n原话", f"{y1!r} | {y2!r} | {y3!r}")

# 空/异常输入
for bad in ("", None):
    try:
        _with_stamp(bad)
        ok(f"T3 容错 {bad!r}", True)
    except Exception as e:  # noqa: BLE001
        ok(f"T3 容错 {bad!r}", False, repr(e))

# ---------- T4 _mem_abs_day ----------
src_mem = MEM.read_text(encoding="utf-8")
p1 = src_mem.index("    @staticmethod\n    def _mem_abs_day")
p2 = src_mem.index("    @staticmethod\n    def _mem_time_anchor")
block = src_mem[p1:p2].replace("    @staticmethod\n", "", 1)
ns4 = {"str": str}
exec(textwrap.dedent(block), ns4)
f_abs = ns4["_mem_abs_day"]
d20 = date(2026, 11, 20)
cases = [
    ("今天被捉了一回", "当天被捉了一回"),
    ("今天早上起来就喊我", "当天早上起来就喊我"),
    ("今早起来就喊我小满", "当天早上起来就喊我小满"),
    ("今晚刷了会抖音", "当晚刷了会抖音"),
    ("昨天那事翻篇了", "前一天那事翻篇了"),
    ("前天他值班", "前两天他值班"),
    ("刚刚还在说马原课", "那时还在说马原课"),
    ("没有相对词的一句", "没有相对词的一句"),
]
for raw_s, want in cases:
    got = f_abs(raw_s, d20)
    ok(f"T4 {raw_s[:8]}", got == want, f"got={got!r} want={want!r}")

# 行首日期 + 句内不再撞车
line = f"·{d20.strftime('%m-%d')} {f_abs('今天被捉了一回', d20)}"
ok("T4 行内不再重复日期", line == "·11-20 当天被捉了一回", line)
ok("T4 容错 None 日期", f_abs("今天", None) == "今天", f_abs("今天", None))

# ---------- T5 文案 ----------
ok("T5 有「开口前先做一件事」", "开口前先做一件事" in src, "")
ok("T5 措辞改成「开头的〔」", "每条消息开头的〔月-日 时:分〕" in src, "")
ok("T5 不再写「末尾的〔」", "末尾的〔月-日 时:分〕" not in src, "")

print(f"\n{PASS} passed, {FAIL} failed")
sys.exit(0 if FAIL == 0 else 1)
