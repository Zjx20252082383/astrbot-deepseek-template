# -*- coding: utf-8 -*-
"""时间感知修复的自测（2026-11-21）。纯本地，不碰线上状态、不发请求。

覆盖：
  T1 py_compile 三个改过的源文件
  T2 历史清洗：〔月-日 时:分〕要留住，"（现在是…）"及其后的动态块要剥干净
  T3 _mem_abs_day：日记句里写死的"今天/今晚/昨天"要换成那一天的具体日期
  T4 recent_block：昨天刷的要写成"昨天"并明说不是刚刚；当天才允许"今天"
  T5 幂等：再跑一次补丁应全部 skip
"""
from __future__ import annotations

import importlib.util
import json
import py_compile
import re
import sys
import tempfile
import textwrap
import time
import types
from datetime import date, datetime, timedelta
from pathlib import Path

BASE = Path(r"E:\Users\zjx\Desktop\deepseek接QQ小号\data\plugins\astrbot_plugin_shihai_behavior")
MAIN = BASE / "main.py"
MEM = BASE / "modules" / "memory.py"
WATCH = BASE / "modules" / "douyin_watch.py"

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


# ---------- T1 语法 ----------
for p in (MAIN, MEM, WATCH):
    try:
        py_compile.compile(str(p), doraise=True)
        ok(f"T1 compile {p.name}", True)
    except py_compile.PyCompileError as e:
        ok(f"T1 compile {p.name}", False, str(e)[:200])


# ---------- T2 历史清洗 ----------
src_main = MAIN.read_text(encoding="utf-8")
line = [l for l in src_main.splitlines() if l.startswith("_TIME_INJECT_RE = ")]
ok("T2 找到 _TIME_INJECT_RE", bool(line))
ns2 = {"re": re}
exec(line[0], ns2)
_rx = ns2["_TIME_INJECT_RE"]

hist_user = ("昨晚十一点多你还说马上睡\n"
             "〔11-20 23:31〕\n"
             "（现在是 2026-11-21 09:01 周六）\n"
             "【这一轮只回一句】20 字以内，别反问、别展开、别分点。\n"
             "【你记得的旧事】\n·11-20 被捉了一回\n")
after = _rx.sub("", hist_user).rstrip()
ok("T2 时间戳留在历史里", "〔11-20 23:31〕" in after, after[:80])
ok("T2 「现在是」被剥掉", "现在是" not in after, after[:80])
ok("T2 动态块被剥掉", "只回一句" not in after and "记得的旧事" not in after, after[:80])
ok("T2 原话完整", after.startswith("昨晚十一点多你还说马上睡"), after[:80])

# 带〔〕但对齐过的历史再过一遍：不能越剥越少
again = _rx.sub("", after).rstrip()
ok("T2 二次清洗幂等", again == after, f"{again!r}")

# ---------- T3 _mem_abs_day ----------
src_mem = MEM.read_text(encoding="utf-8")
a = src_mem.index("    @staticmethod\n    def _mem_abs_day")
b = src_mem.index("    @staticmethod\n    def _mem_time_anchor")
block = src_mem[a:b].replace("    @staticmethod\n", "", 1)
ns3 = {"timedelta": timedelta, "str": str}
exec(textwrap.dedent(block), ns3)
f_abs = ns3["_mem_abs_day"]

d20 = date(2026, 11, 20)
cases = [
    ("今天被捉了一回", "当天被捉了一回"),
    ("今晚刷了会抖音", "当晚刷了会抖音"),
    ("今早起来就喊我小满", "当天早上起来就喊我小满"),
    ("昨天那事翻篇了", "前一天那事翻篇了"),
    ("刚刚还在说马原课", "那时还在说马原课"),
    ("前天他值班", "前两天他值班"),
    ("没有相对词的一句", "没有相对词的一句"),
]
for raw, want in cases:
    got = f_abs(raw, d20)
    ok(f"T3 {raw[:8]}", got == want, f"got={got!r} want={want!r}")

# 不能用会崩的输入
for bad in ("", None, 123):
    try:
        f_abs(bad, d20)
        ok(f"T3 容错 {bad!r}", True)
    except Exception as e:  # noqa: BLE001
        ok(f"T3 容错 {bad!r}", False, repr(e))

# ---------- T4 recent_block ----------
pkg = types.ModuleType("shihai_mods")
pkg.__path__ = []
sys.modules["shihai_mods"] = pkg
ast = types.ModuleType("astrbot")
api = types.ModuleType("astrbot.api")
api.logger = types.SimpleNamespace(info=lambda *a, **k: None,
                                   warning=lambda *a, **k: None,
                                   error=lambda *a, **k: None,
                                   debug=lambda *a, **k: None)
ast.api = api
sys.modules["astrbot"] = ast
sys.modules["astrbot.api"] = api
pp = types.ModuleType("shihai_mods.provider_pick")
pp.pick_provider = lambda *a, **k: (None, "")
pp.log_len = lambda *a, **k: None
sys.modules["shihai_mods.provider_pick"] = pp

spec = importlib.util.spec_from_file_location("shihai_mods.douyin_watch", str(WATCH))
wmod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(wmod)

tmp = Path(tempfile.gettempdir()) / "_t_watch_state.json"
now = time.time()


def _state(at):
    return {"items": [{"at": at, "kind": "feed",
                       "titles": ["压力一只大肥鱼？ #deepseek #ai动画",
                                  "野牛Major：双教之战 #CS2"]}],
            "seen": [], "acts": [], "runs": []}


wmod.STATE_FILE = tmp

tmp.write_text(json.dumps(_state(now - 3600), ensure_ascii=False), encoding="utf-8")
s_today = wmod.recent_block()
ok("T4 当天用「今天」", "【今天 " in s_today, s_today[:60])
ok("T4 当天不写『不是刚刚』", "不是你刚刚刷的" not in s_today, s_today[:60])
ok("T4 标题在", "大肥鱼" in s_today, s_today[:60])

y = datetime.now().replace(hour=23, minute=16, second=0, microsecond=0) - timedelta(days=1)
tmp.write_text(json.dumps(_state(y.timestamp()), ensure_ascii=False), encoding="utf-8")
s_y = wmod.recent_block()
ok("T4 昨天用「昨天」", "【昨天 " in s_y, s_y[:60])
ok("T4 昨天明说不是刚刚", "不是你刚刚刷的" in s_y, s_y[:60])
ok("T4 昨天不再出现「刚看到的」", "刚看到的" not in s_y, s_y[:60])

d3 = datetime.now() - timedelta(days=3)
tmp.write_text(json.dumps(_state(d3.timestamp()), ensure_ascii=False), encoding="utf-8")
s_3 = wmod.recent_block()
ok("T4 超过两天不注入", s_3 == "", s_3[:60])

tmp.unlink(missing_ok=True)

# ---------- T5 源码里的关键改动都在 ----------
ok("T5 main 有〔时间戳〕注入", "〔\" + time.strftime(\"%m-%d %H:%M\") + \"〕" in src_main)
ok("T5 main 有【时间】纪律", "【时间】每条消息开头的〔" in src_main)
ok("T5 memory 有 _mem_abs_day", "def _mem_abs_day" in src_mem)
ok("T5 memory 时间锚已去重", '"（现在是" not in str(getattr(req, "prompt", "") or "")' in src_mem)
ok("T5 memory 时间线走绝对日期", "self._mem_abs_day(text, d)" in src_mem)

print(f"\n{PASS} passed, {FAIL} failed")
sys.exit(0 if FAIL == 0 else 1)
