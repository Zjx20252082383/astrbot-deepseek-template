"""HTTP 层闭环自测：假手机轮询 6191，真接口派指令。

跑法（serve.py 已重启后）：python scripts/phone_http_test.py
不碰真手机，只是在本机假装一部手机来拉指令，验证四个路由能通、回执能回来。
"""

import json
import sys
import threading
import time
import urllib.request

BASE = "http://127.0.0.1:6191"
stop_flag = threading.Event()


def call(path: str, payload: dict | None = None, timeout: float = 6, method: str = "POST"):
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(BASE + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def fake_phone():
    """按 note 决定成功还是报错：note 里带 fail 就回错误。
"""
    while not stop_flag.is_set():
        try:
            task = call("/api/phone/next?wait=2&id=fake-phone", None, timeout=6, method="GET")
        except Exception as e:  # noqa: BLE001
            print(f"    [假手机] 拉取出错 {type(e).__name__}: {e}")
            time.sleep(0.5)
            continue
        if task.get("status") != "task":
            continue
        job = task.get("task") or {}
        note = str(job.get("note") or "")
        ok = "fail" not in note
        suffix = "" if ok else "(故意失败)"
        detail = f"模拟执行 {job.get('action')}{suffix}"
        try:
            call("/api/phone/result",
                 {"id": job.get("id"), "ok": ok, "detail": detail}, timeout=6)
        except Exception as e:  # noqa: BLE001
            print(f"    [假手机] 回执出错 {type(e).__name__}: {e}")


def main() -> int:
    ok_all = True
    print("[0] ping")
    try:
        print("   ", call("/api/ping", None, method="GET"))
    except Exception as e:  # noqa: BLE001
        print(f"    FAIL serve.py 没起来：{e}")
        return 1

    t = threading.Thread(target=fake_phone, daemon=True)
    t.start()
    time.sleep(1.0)

    print("[1] 下发 tap，等回执")
    t0 = time.time()
    r = call("/api/phone/action", {"action": "tap", "args": {"x": 0.5, "y": 0.5},
                                  "note": "自测点击", "wait": 10}, timeout=20)
    print("   ", r)
    ok_all &= r.get("status") == "ok"
    ok_all &= "模拟执行" in (r.get("detail") or "")

    print("[2] 下发一条故意失败的，错误要原样回来")
    r = call("/api/phone/action", {"action": "back", "args": {},
                                   "note": "fail 测试", "wait": 10}, timeout=20)
    print("   ", r)
    ok_all &= r.get("status") == "error"
    ok_all &= "故意失败" in (r.get("detail") or "")

    print("[3] 状态接口")
    s = call("/api/phone/status", None, timeout=8, method="GET")
    print("   ", s)
    ok_all &= s.get("phone_online") is True
    ok_all &= int(s.get("ago", 99)) <= 5

    print("[4] 关了假手机，应报「手机没来取」")
    stop_flag.set()
    time.sleep(2.5)
    t0 = time.time()
    r = call("/api/phone/action", {"action": "back", "args": {}, "note": "", "wait": 5}, timeout=20)
    print("   ", r, f"耗时 {time.time() - t0:.1f}s")
    ok_all &= r.get("status") == "timeout"

    print("\n结果：" + ("全部通过" if ok_all else "有失败项"))
    return 0 if ok_all else 1


if __name__ == "__main__":
    sys.exit(main())
