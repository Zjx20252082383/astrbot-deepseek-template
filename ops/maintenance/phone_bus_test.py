"""离线验证手机指令队列（不启动 HTTP 服务，直接测 serve.py 里的函数）。

跑法：python scripts/phone_bus_test.py
会在临时目录里模拟一部手机：来拉指令、执行、回执，把成功/超时/积压/错误四条路径都走一遍。
"""

import os
import sys
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "src", "front_end"))
sys.path.insert(0, os.path.join(ROOT, "ops", "maintenance"))

import serve  # noqa: E402


def check(name: str, cond: bool, extra: str = "") -> bool:
    print(("  OK  " if cond else "  FAIL") + f" {name}" + (f" —— {extra}" if extra else ""))
    return bool(cond)


def fake_phone(ok: bool = True, detail: str = "点击(0.5,0.8) 完成"):
    """模拟手机端：拉一条、回一条。
"""

    def run():
        task = serve._phone_take(3.0)
        if task is None:
            print("    [假手机] 没拉到任务")
            return
        serve._phone_finish(task["id"], ok, detail)

    t = threading.Thread(target=run, daemon=True)
    t.start()
    return t


def main() -> int:
    passed = True

    print("[1] 参数校验")
    cases = [
        ("陌生动作", lambda: serve._phone_prepare("rm_rf", {}), True),
        ("read 已关", lambda: serve._phone_prepare("read", {"limit": 2000}), True),
        ("tap 缺坐标", lambda: serve._phone_prepare("tap", {}), True),
        ("tap 正常", lambda: serve._phone_prepare("tap", {"x": 0.5, "y": 0.8}), False),
        ("tap 越界被夹", lambda: serve._phone_prepare("tap", {"x": 1.7, "y": -0.2}), False),
        ("swipe 正常", lambda: serve._phone_prepare(
            "swipe", {"x1": 0.5, "y1": 0.8, "x2": 0.5, "y2": 0.3}), False),
        ("open 缺名字", lambda: serve._phone_prepare("open", {}), True),
        ("set_alarm 正常", lambda: serve._phone_prepare(
            "set_alarm", {"hour": 7, "minute": 30, "label": "起床"}), False),
        ("set_alarm 只有小时", lambda: serve._phone_prepare("set_alarm", {"hour": 7}), False),
        ("set_alarm 缺小时", lambda: serve._phone_prepare("set_alarm", {}), True),
        ("set_alarm 小时越界被夹", lambda: serve._phone_prepare(
            "set_alarm", {"hour": 25, "minute": 90}), False),
        ("open_url 正常", lambda: serve._phone_prepare(
            "open_url", {"url": "douyin://home"}), False),
        ("open_url 没协议头", lambda: serve._phone_prepare(
            "open_url", {"url": "www.douyin.com"}), True),
        ("open_url 空", lambda: serve._phone_prepare("open_url", {}), True),
    ]
    for name, fn, should_raise in cases:
        try:
            out = fn()
            passed &= check(name + "（应通过）", not should_raise, str(out))
        except ValueError as e:
            passed &= check(name + "（应被拒）", should_raise, str(e))

    print("[2] 手机在线：入队 → 拉走 → 回执")
    phone = fake_phone(True)
    t0 = time.time()
    res = serve._phone_enqueue("tap", {"x": 0.52, "y": 0.81}, "点一下搜索框", wait=10)
    phone.join(timeout=1)
    passed &= check("状态 ok", res.get("status") == "ok", str(res))
    passed &= check("带回执详情", "点击" in (res.get("detail") or ""), str(res.get("detail")))
    passed &= check("耗时 < 2 秒", time.time() - t0 < 2.0, f"{time.time() - t0:.2f}s")

    print("[3] 手机不在线：等满超时并说明原因")
    res = serve._phone_enqueue("back", {}, "", wait=2)
    passed &= check("状态 timeout", res.get("status") == "timeout", str(res))
    passed &= check("提示是手机没取走", "没来取" in (res.get("message") or ""), str(res.get("message")))
    passed &= check("队列没留残渣", len(serve.PHONE_QUEUE) == 0, str(serve.PHONE_QUEUE))

    print("[4] 手机执行失败：错误原样带回")
    phone = fake_phone(False, "无障碍服务没开")
    res = serve._phone_enqueue("open", {"app": "抖音"}, "", wait=10)
    phone.join(timeout=1)
    passed &= check("状态 error", res.get("status") == "error", str(res))
    passed &= check("错误文本保留", "无障碍" in (res.get("detail") or ""), str(res.get("detail")))

    print("[5] 积压上限：连塞 7 条，第 7 条该被拒")
    serve.PHONE_QUEUE.clear()
    results = [serve._phone_enqueue("tap", {"x": 0.1, "y": 0.1}, "", wait=0)
               for _ in range(7)]
    rejected = [r for r in results if r.get("status") == "error"]
    passed &= check("第 7 条被拒", len(rejected) == 1, str(len(rejected)))
    passed &= check("前 6 条已入队", len(serve.PHONE_QUEUE) == 6, str(len(serve.PHONE_QUEUE)))
    serve.PHONE_QUEUE.clear()

    print("[6] 状态接口")
    serve.PHONE_LAST_SEEN[0] = time.time()
    st = serve._phone_status()
    passed &= check("在线判定正确", st.get("phone_online") is True, str(st))
    serve.PHONE_LAST_SEEN[0] = time.time() - 100
    st = serve._phone_status()
    passed &= check("100 秒前判为离线", st.get("phone_online") is False, str(st))

    print("\n结果：" + ("全部通过" if passed else "有失败项"))
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
