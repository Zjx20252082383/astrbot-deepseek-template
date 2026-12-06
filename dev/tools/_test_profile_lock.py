# -*- coding: utf-8 -*-
"""profile_lock 的本地自测（2026-11-21，配合踩坑 #20261121-03）。

只测锁本身，不启动 Chrome、不碰抖音账号——真起浏览器会动登录态，不适合当单元测试。
覆盖：拿锁 / 重入 / 释放 / 排队等待 / pid 探活清僵尸 / 超时保护 / 不误删活锁。

用法：python tools\_test_profile_lock.py
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "douyin_post"))
import profile_lock as pl  # noqa: E402

PY = sys.executable
LOCK = pl.LOCK_FILE

CHILD_TMPL = """
import sys, time
sys.path.insert(0, r"%s")
import profile_lock as p
ok = p.acquire(timeout=30, tag="child-holder")
print("CHILD_ACQ", ok, flush=True)
time.sleep(%s)
p.release()
print("CHILD_REL", flush=True)
"""

results = []


def case(name, ok, detail=""):
    results.append((name, bool(ok), detail))
    print(("[PASS] " if ok else "[FAIL] ") + name + (("  " + detail) if detail else ""))


def spawn_holder(seconds: float):
    code = CHILD_TMPL % (str(ROOT / "scripts" / "douyin_post"), seconds)
    p = subprocess.Popen([PY, "-c", code], stdout=subprocess.PIPE,
                         stderr=subprocess.STDOUT, text=True,
                         encoding="utf-8", creationflags=0x08000000)
    line = p.stdout.readline().strip()
    return p, line


def main() -> int:
    # 前置保护：如果此刻真有一个活进程占着锁，直接退出，别把线上任务搅了。
    cur = pl.current()
    if cur and pl._pid_alive(int(cur.get("pid") or 0)):
        print("SKIP: 当前锁被活进程持有 %s" % cur)
        return 0
    backup = LOCK.read_text(encoding="utf-8") if LOCK.exists() else None

    try:
        # T1 空闲时立刻拿到
        if LOCK.exists():
            LOCK.unlink(missing_ok=True)
        t0 = time.time()
        ok = pl.acquire(timeout=2, tag="t1")
        case("T1 空闲时拿锁", ok and (time.time() - t0) < 1.0,
             "耗时 %.2fs" % (time.time() - t0))

        info = pl.current()
        case("T2 锁里写了 pid/tag", info.get("pid") == os.getpid() and info.get("tag") == "t1",
             str(info))

        # T3 同进程重入立刻放行（不能自己把自己卡死）
        t0 = time.time()
        ok = pl.acquire(timeout=1, tag="t3")
        case("T3 同进程重入", ok and (time.time() - t0) < 0.2,
             "耗时 %.2fs" % (time.time() - t0))

        # T4 释放后文件消失
        t1 = time.time()
        pl.release()
        case("T4 释放即消失", (not LOCK.exists()) and (time.time() - t1) < 0.2,
             "耗时 %.2fs" % (time.time() - t1))

        # T5 排队：子进程占 3 秒，主进程最多等 6 秒，应该能排到
        p, line = spawn_holder(3.0)
        case("T5 子进程成功占锁", "CHILD_ACQ True" in line, line)
        t0 = time.time()
        ok = pl.acquire(timeout=6, tag="t5")
        waited = time.time() - t0
        case("T6 排队等到前一个放锁", ok and 1.5 <= waited <= 6.0, "等了 %.2fs" % waited)
        pl.release()
        p.wait(timeout=10)

        # T7 僵尸 pid：写一个绝不存在的 pid，应该立刻清掉
        LOCK.parent.mkdir(parents=True, exist_ok=True)
        LOCK.write_text(json.dumps({"pid": 999999999, "tag": "ghost", "ts": int(time.time())}),
                        encoding="utf-8")
        t0 = time.time()
        ok = pl.acquire(timeout=2, tag="t7")
        case("T7 pid 死了立刻清锁", ok and (time.time() - t0) < 1.5,
             "耗时 %.2fs" % (time.time() - t0))
        pl.release()

        # T8 老格式纯时间戳、刚写的 → 60 秒内不删，应该等到超时
        LOCK.write_text(str(int(time.time())), encoding="utf-8")
        t0 = time.time()
        ok = pl.acquire(timeout=1.5, tag="t8")
        case("T8 不误删刚写的旧格式锁", (not ok) and (time.time() - t0) >= 1.2,
             "耗时 %.2fs" % (time.time() - t0))
        LOCK.unlink(missing_ok=True)

        # T9 老格式纯时间戳、mtime 改成 700 秒前 → 按 too-old 清掉
        LOCK.write_text(str(int(time.time())), encoding="utf-8")
        old = time.time() - 700
        os.utime(LOCK, (old, old))
        t0 = time.time()
        ok = pl.acquire(timeout=2, tag="t9")
        case("T9 超时旧格式按僵尸清", ok and (time.time() - t0) < 1.5,
             "耗时 %.2fs" % (time.time() - t0))
        pl.release()

        # T10 超时保护：子进程占 5 秒，主进程只等 1.5 秒 → 必须失败而不是卡住
        p, line = spawn_holder(5.0)
        if "CHILD_ACQ True" not in line:
            case("T10 子进程二次占锁", False, line)
        else:
            t0 = time.time()
            ok = pl.acquire(timeout=1.5, tag="t10")
            waited = time.time() - t0
            case("T10 久等不到会按时放弃", (not ok) and 1.3 <= waited <= 2.5,
                 "等了 %.2fs" % waited)
        p.wait(timeout=12)

        # T11 busy_text 不吓人
        LOCK.write_text(json.dumps({"pid": 999999999, "tag": "web_douyin:publish"}),
                        encoding="utf-8")
        pl.release()
        LOCK.write_text(json.dumps({"pid": 999999999, "tag": "web_douyin:publish",
                                    "ts": int(time.time())}), encoding="utf-8")
        txt = pl.busy_text("web_douyin:publish")
        case("T11 忙时话术", ("发布作品" in txt) and ("不用重新扫码" in txt) and ("pid" not in txt) and ("别立刻重试" in txt), txt)
        LOCK.unlink(missing_ok=True)
    finally:
        if backup is not None and not LOCK.exists():
            LOCK.write_text(backup, encoding="utf-8")

    bad = [r for r in results if not r[1]]
    print("\n%d/%d 通过" % (len(results) - len(bad), len(results)))
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())
