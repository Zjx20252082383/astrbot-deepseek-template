# -*- coding: utf-8 -*-
"""验证 web_douyin 这条链路真的接上了 profile 锁（2026-11-21，踩坑 #20261121-03）。

不启动 Chrome：只 import 模块、调 _ensure_profile_lock()，所以不会碰登录态。
测两件事：
  1. 单进程能拿到锁，且 web_douyin 里 _LOCK_READY 被置位；
  2. 两个 web_douyin 进程同时起，后一个会排队等前一个（而不是直接撞 profile）。

用法：python tools\_test_web_douyin_lock.py
"""
from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "douyin_post"))
import profile_lock as pl  # noqa: E402

PY = sys.executable
CODE = """
import sys, time
sys.path.insert(0, r"__DIR__")
sys.argv = ["web_douyin.py", "__TAG__"]
import web_douyin as w
t = time.time()
w._ensure_profile_lock()
print("ACQ", w._LOCK_READY, "%.2f" % (time.time() - t), flush=True)
time.sleep(__HOLD__)
print("DONE", flush=True)
"""


def run(tag: str, hold: float):
    code = (CODE.replace("__DIR__", str(ROOT / "scripts" / "douyin_post"))
                .replace("__TAG__", tag)
                .replace("__HOLD__", str(hold)))
    return subprocess.Popen([PY, "-c", code], stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                            creationflags=0x08000000)


def main() -> int:
    cur = pl.current()
    if cur and pl._pid_alive(int(cur.get("pid") or 0)):
        print("SKIP: 锁被活进程持有 %s" % cur)
        return 0
    ok_all = True

    # 1) 单进程
    p1 = run("publish", 0.2)
    line1 = p1.stdout.readline().strip()
    p1.wait(timeout=15)
    ok = "ACQ True" in line1
    print(("[PASS] " if ok else "[FAIL] ") + "单进程接锁  " + line1)
    ok_all &= ok

    # 2) 两个同时起，后一个必须排队
    pa = run("reply", 2.5)
    la = pa.stdout.readline().strip()
    if "ACQ True" not in la:
        print("[FAIL] 先起进程没拿到锁  " + la)
        pa.wait(timeout=15)
        return 1
    time.sleep(0.15)
    t0 = time.time()
    pb = run("likes", 0.2)
    lb = pb.stdout.readline().strip()
    waited = time.time() - t0
    pa.wait(timeout=20)
    pb.wait(timeout=20)
    ok = ("ACQ True" in lb) and (waited >= 1.2)
    try:
        cost = float(lb.split()[-1]) if len(lb.split()) >= 3 else -1
    except Exception:
        cost = -1
    print(("[PASS] " if ok else "[FAIL] ") +
          "后起进程排队  %s  实际等待 %.2fs  自身拿锁耗时 %.2fs" % (lb, waited, cost))
    ok_all &= ok

    # 3) 两个都结束后锁应已释放
    ok = not pl.LOCK_FILE.exists()
    print(("[PASS] " if ok else "[FAIL] ") + "进程退出后自动放锁")
    ok_all &= ok

    print("\n结果：" + ("全部通过" if ok_all else "有失败项"))
    return 0 if ok_all else 1


if __name__ == "__main__":
    sys.exit(main())
