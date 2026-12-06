"""抖音定时刷的排班自测：一天三个时段，每个时段只许放一次。

12-01 那天的真实故障：汇报 23:45 发了一遍，23:53 又发一遍；feed 在
22:12 / 22:22 / 22:48 各放一次，search 在 23:11 / 23:13 各放一次。
根因是 `_next_run` 每圈重抽 jitter，只排除"算出来已过"的候选。

这个脚本不碰状态文件、不开浏览器，只在内存里推一遍时钟，
验三件事：
  T1 一天正好三个时段，各一次（不多不少）
  T2 放完的时段当天不会再被排到
  T3 跨零点之后仍是三个，不串到前一天

跑法：python tools/douyin_slot_selftest.py
"""

from __future__ import annotations

import random
import sys
from datetime import datetime, timedelta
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


def make_obj(seed: int) -> dw.DouyinWatch:
    obj = dw.DouyinWatch.__new__(dw.DouyinWatch)
    obj.SLOTS = dw.DouyinWatch.SLOTS
    obj.SLOT_JITTER_MIN = dw.DouyinWatch.SLOT_JITTER_MIN
    obj._fired = {}
    obj._jit = {}
    random.seed(seed)
    return obj


def walk_day(seed: int, start: datetime) -> list[tuple[str, str]]:
    """按 _loop 的方式推时钟：算下一次 → 跳过等待 → 记已放。

    只收同一天的事件（跨天就停），用来验"一天三个、各一次"。
    """
    obj = make_obj(seed)
    now = start
    day = start.strftime("%Y-%m-%d")
    out: list[tuple[str, str]] = []
    for _ in range(3):                      # 一天就三次，多出来说明在重放
        delay, kind = obj._next_run(now)
        now = now + timedelta(seconds=delay)
        if now.strftime("%Y-%m-%d") != day:
            break
        out.append((now.strftime("%m-%d %H:%M"), kind))
        obj._fired[now.strftime("%Y-%m-%d") + ":" + kind] = now.strftime("%Y-%m-%d %H:%M")
    return out


def main() -> int:
    print("抖音排班自测（内存推时钟，不碰状态文件）")

    print("\nT1 一天三个时段，各一次")
    for seed in (1, 7, 42, 99):
        got = walk_day(seed, datetime(2026, 12, 1, 21, 50))
        kinds = [k for _, k in got]
        check(f"seed={seed} 正好 3 次", len(got) == 3, str(got))
        check(f"seed={seed} feed/search/report 各一次",
              sorted(kinds) == ["feed", "report", "search"], str(kinds))

    print("\nT2 同一天里同一个时段不会被重排（这是 12-01 重复汇报的直接原因）")
    obj = make_obj(5)
    now = datetime(2026, 12, 1, 23, 45, 0)   # 假设汇报刚在 23:45 放完
    obj._fired["2026-12-01:report"] = "2026-12-01 23:45"
    delay, kind = obj._next_run(now)
    check("23:45 放完后，下一次不再是 report", kind != "report", f"{delay:.0f}s {kind}")
    check("下一次落在第二天", now + timedelta(seconds=delay) > datetime(2026, 12, 2, 0, 0),
          (now + timedelta(seconds=delay)).strftime("%m-%d %H:%M"))

    print("\nT3 从 23:59 跨零点：先排第二天，第二天仍只三个")
    obj = make_obj(11)
    now = datetime(2026, 12, 1, 23, 59, 30)
    delay, kind = obj._next_run(now)
    nxt = now + timedelta(seconds=delay)
    check("零点前算出来的是第二天的事件", nxt.strftime("%Y-%m-%d") == "2026-12-02",
          nxt.strftime("%m-%d %H:%M") + " " + kind)
    got = walk_day(11, datetime(2026, 12, 2, 0, 0, 1))
    days = {d[:5] for d, _ in got}
    check("第二天三个事件都落在当天", days == {"12-02"}, str(got))
    check("第二天也是 3 次", len(got) == 3, str(got))

    print("\nT4 老毛病对照：同一天里 feed 只能出现 1 次")
    got = walk_day(3, datetime(2026, 12, 1, 22, 0, 0))
    check("feed 只出现 1 次", [k for _, k in got].count("feed") == 1, str(got))

    print("\n" + "=" * 60)
    if FAIL:
        print(f"失败 {FAIL} 项")
        return 1
    print("全部通过。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
