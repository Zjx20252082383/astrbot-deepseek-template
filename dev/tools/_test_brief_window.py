# -*- coding: utf-8 -*-
"""2026-11-21 承诺 36 小时窗口自测（只读真实账本，不写）。"""
import importlib.util
import json
import sys
import tempfile
import time
from pathlib import Path

PLUG = Path(r"E:\Users\zjx\Desktop\deepseek接QQ小号\data\plugins\astrbot_plugin_shihai_behavior")
CM_FILE = PLUG / "modules" / "commitments.py"
REAL = Path(r"E:\Users\zjx\Desktop\deepseek接QQ小号\data\plugin_data\astrbot_plugin_qq_toolbox\memory_v2\commitments.json")

spec = importlib.util.spec_from_file_location("commitments_under_test", CM_FILE)
cm = importlib.util.module_from_spec(spec)
sys.modules["commitments_under_test"] = cm   # dataclass 需要模块在 sys.modules 里
spec.loader.exec_module(cm)

PASS = 0
FAIL = []


def check(name, cond, detail=""):
    global PASS
    if cond:
        PASS += 1
        print(f"  ✅ {name}")
    else:
        FAIL.append(f"{name} {detail}")
        print(f"  ❌ {name} {detail}")


def fresh():
    p = Path(tempfile.mkdtemp()) / "c.json"
    return cm.CommitmentLedger(p)


H = 3600
now = time.time()

print("T1 5 天后到期 → 不进注入清单")
l = fresh()
l.add("owner", "图书馆前台值班", due_ts=now + 5 * 24 * H, due_text="周二晚17:30", repeat="weekly")
check("brief 为空", l.brief("owner", now) == "", repr(l.brief("owner", now)))

print("T2 12 小时后到期 → 进清单")
l = fresh()
l.add("owner", "交作业", due_ts=now + 12 * H)
b = l.brief("owner", now)
check("含交作业", "交作业" in b, b)
check("显示还有小时", "还有 12 小时" in b, b)

print("T3 30 分钟后 → 还有分钟")
l = fresh()
l.add("owner", "开会", due_ts=now + 0.5 * H)
b = l.brief("owner", now)
check("含开会", "开会" in b, b)
check("还有分钟", "还有 30 分钟" in b, b)

print("T4 没时间的账仍列")
l = fresh()
l.add("owner", "改天一起吃饭", due_ts=0)
b = l.brief("owner", now)
check("含改天", "改天一起吃饭" in b, b)
check("标注没说时间", "没说时间" in b, b)

print("T5 已过期 2 小时 → 不列")
l = fresh()
l.add("owner", "过期的事", due_ts=now - 2 * H)
check("brief 为空", l.brief("owner", now) == "", repr(l.brief("owner", now)))

print("T6 weekly 推到下周 → 不列；推到明天 → 列")
l = fresh()
cid = l.add("owner", "每周值班", due_ts=now + 6 * 24 * H, repeat="weekly")
check("6 天后不列", "每周值班" not in l.brief("owner", now))
l.items[cid].due_ts = now + 20 * H
check("20 小时后列", "每周值班" in l.brief("owner", now))

print("T7 边界：35h 列 / 37h 不列")
for hh, want in ((35, True), (37, False)):
    l = fresh()
    l.add("owner", f"边界{hh}", due_ts=now + hh * H)
    got = f"边界{hh}" in l.brief("owner", now)
    check(f"{hh}h {'列' if want else '不列'}", got == want)

print("T8 晨报同口径（复算 main.py 的过滤表达式）")
rows = [{"due_ts": now + 35 * H}, {"due_ts": now + 37 * H}, {"due_ts": 0},
        {"due_ts": now - H}]
kept = [r for r in rows
        if not float(r.get("due_ts", 0) or 0)
        or 0 < (float(r["due_ts"]) - now) <= 36 * H]
check("保留 2 条（35h + 无时间）", len(kept) == 2, str(len(kept)))

print("T9 真实账本：值班那条现在不该进注入")
if REAL.exists():
    real = cm.CommitmentLedger(REAL)
    b = real.brief("owner", time.time(), max_n=5)
    check("真实 brief 不含图书馆值班", "图书馆" not in b, b or "(空)")
    check("真实 brief 不含任何 36h 外账", b == "" or "还有" in b)
    print("    真实 brief 输出:", b.replace("\n", " | ") if b else "(空)")
else:
    check("真实账本存在", False, str(REAL))

print()
print(f"通过 {PASS} 项，失败 {len(FAIL)} 项")
for f in FAIL:
    print("  FAIL:", f)
sys.exit(0 if not FAIL else 1)
