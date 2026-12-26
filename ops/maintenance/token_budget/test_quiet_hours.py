"""错峰闸门单测：忙/闲判定、到闲时的秒数、以及与"免打扰"的语义分离。

跑法：
    python scripts/token_budget/test_quiet_hours.py
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PLUGIN = ROOT / "plugins" / "astrbot_plugin_shihai_behavior"
sys.path.insert(0, str(PLUGIN))

from modules import quiet_hours as qh  # noqa: E402


def ts_at(hour: int, minute: int = 0) -> float:
    lt = time.localtime()
    return time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, hour, minute, 0, 0, 0, -1))


PASS = FAIL = 0


def check(label: str, cond: bool, detail: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS {label}")
    else:
        FAIL += 1
        print(f"  FAIL {label} {detail}")


print("场景 1：忙时边界（08:00 进、22:00 出）")
for h, want in [(7, False), (8, True), (12, True), (21, True), (22, False), (23, False), (0, False)]:
    check(f"{h:02d}:00 忙={want}", qh.is_peak(ts_at(h)) == want)
check("忙闲严格互补", all(qh.is_peak(ts_at(h)) != qh.is_quiet(ts_at(h)) for h in range(24)))

print("场景 2：距闲时秒数")
d = qh.seconds_to_quiet(ts_at(15, 30))
check("15:30 距 22:00 ≈ 6.5h", abs(d / 3600 - 6.5) < 0.02, f"got {d/3600:.2f}h")
check("闲时内返回 0", qh.seconds_to_quiet(ts_at(23)) == 0.0)

print("场景 3：21:59 仍在忙时，22:00 转闲时")
check("21:59 忙", qh.is_peak(ts_at(21, 59)))
check("22:00 闲", qh.is_quiet(ts_at(22, 0)))
check("21:59 距闲时 < 60s", qh.seconds_to_quiet(ts_at(21, 59)) <= 60.0)

print("场景 4：describe 不抛异常且含时段")
for h in (3, 10, 23):
    s = qh.describe(ts_at(h))
    check(f"{h:02d} 描述可读", ("闲时" in s or "忙时" in s), s)

print(f"\n结果：{PASS} 通过 / {FAIL} 失败")
sys.exit(1 if FAIL else 0)
