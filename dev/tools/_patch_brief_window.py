# -*- coding: utf-8 -*-
"""2026-11-21：承诺注入/晨报加 36 小时窗口。

原因：原来只要"没到期"就把账全塞进上下文，一条「周二值班」
从记下那天起天天挂在 prompt 里，小满于是每天都提一句。
本脚本做三处精确替换，幂等：已改过就跳过。
"""
import io
import sys
from pathlib import Path

PLUG = Path(r"E:\Users\zjx\Desktop\deepseek接QQ小号\data\plugins\astrbot_plugin_shihai_behavior")
CM = PLUG / "modules" / "commitments.py"
MAIN = PLUG / "main.py"


def read(p: Path):
    b = p.read_bytes()
    bom = b.startswith(b"\xef\xbb\xbf")
    return b.decode("utf-8-sig"), bom


def write(p: Path, text: str, bom: bool):
    data = text.encode("utf-8")
    p.write_bytes((b"\xef\xbb\xbf" if bom else b"") + data)


OLD_CONST = """DUE_SOON_SEC = 2 * 3600      # 2 小时内到期 → 提示"快到期"
OVERDUE_GRACE = 30 * 60      # 过期 30 分钟后才算 missed，给时差错峰留余量"""

NEW_CONST = """DUE_SOON_SEC = 2 * 3600      # 2 小时内到期 → 提示"快到期"
OVERDUE_GRACE = 30 * 60      # 过期 30 分钟后才算 missed，给时差错峰留余量
# 注入与晨报只看这个窗口内的账（2026-11-21）。
# 原来看门狗把"没到期"的账全塞进上下文，一条「周二值班」记下之后天天挂在 prompt 里，
# 小满就每天都要提一句——这正是"我让他记，他每天都提醒"的来源。
BRIEF_WINDOW_SEC = 36 * 3600"""

OLD_BRIEF = """        # 过期的不再提（已经过了的事，翻出来说只会烦）
        rows = [x for x in rows if not x.due_ts or x.due_ts > now]"""

NEW_BRIEF = """        # 过期的不再提（已经过了的事，翻出来说只会烦）；太远的也不提。
        # 2026-11-21：原来"没到期就列"，一条「周二值班」从记下那天起就天天
        # 挂在上下文里。现在只列 BRIEF_WINDOW_SEC 内到期的账。
        rows = [x for x in rows
                if not x.due_ts or 0 < (x.due_ts - now) <= BRIEF_WINDOW_SEC]"""

OLD_MAIN = """        rows = sorted(rows, key=lambda x: (x.due_ts or float("inf")))"""

NEW_MAIN = """        # 2026-11-21：与 commitments.BRIEF_WINDOW_SEC 同口径——
        # 晨报只列 36 小时内到期的账，远期的留在账本里不天天念。
        _now_b = time.time()
        rows = [x for x in rows
                if not float(getattr(x, "due_ts", 0) or 0)
                or 0 < (float(x.due_ts) - _now_b) <= 36 * 3600]
        rows = sorted(rows, key=lambda x: (x.due_ts or float("inf")))"""


def patch(path: Path, pairs, name):
    text, bom = read(path)
    changed = 0
    for old, new in pairs:
        if new.split("\n")[0] in text and old not in text:
            print(f"  [skip] {name}: 已是新版")
            continue
        if text.count(old) != 1:
            print(f"  [FAIL] {name}: 命中 {text.count(old)} 次，拒绝改")
            return False
        text = text.replace(old, new)
        changed += 1
    if changed:
        write(path, text, bom)
    print(f"  [ok] {name}: 替换 {changed} 处")
    return True


ok1 = patch(CM, [(OLD_CONST, NEW_CONST), (OLD_BRIEF, NEW_BRIEF)], "commitments.py")
ok2 = patch(MAIN, [(OLD_MAIN, NEW_MAIN)], "main.py")
sys.exit(0 if (ok1 and ok2) else 1)
