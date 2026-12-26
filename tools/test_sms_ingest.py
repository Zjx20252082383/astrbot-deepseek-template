# -*- coding: utf-8 -*-
"""落账 + 过滤器自测：快递短信不能被当验证码丢掉，且要能解析出待办字段。
"""
import sys
import tempfile
from pathlib import Path

PROJ = Path(r"E:\Users\zjx\Desktop\deepseek接QQ小号")
sys.path.insert(0, str(PROJ / "src" / "front_end"))

import serve  # noqa: E402

SMS = ("【顺丰速运】您有一个快递已到达菜鸟驿站(大学城店)，取件码:8-1-302，请及时领取")
OK = True


def check(name, cond, extra=""):
    global OK
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  -> {extra}"))
    OK = OK and bool(cond)


passed, reason, text = serve.SMS_FILTER.check("95338", SMS)
check("快递短信不被当验证码过滤", passed, reason)

# 2) 真正的验证码仍要拦
passed2, reason2, _ = serve.SMS_FILTER.check("106900", "【某平台】您的验证码是 482913，5 分钟内有效")
check("真验证码仍被拦", not passed2 and reason2 == "verification", reason2)

# 3) 快递解析
exp = serve._sms_express_of(SMS)
check("解析出承运商", exp and exp.get("carrier") == "顺丰", exp)
check("解析出取件码", exp and exp.get("pickup") == "8-1-302", exp)
check("解析出驿站", exp and "菜鸟驿站" in (exp.get("place") or ""), exp)

exp_via_station = serve._sms_express_of(
    "【菜鸟驿站】您的韵达快递已到站，取件码：6-4-311，请于今日 21:30 前领取")
check("驿站开头的短信仍认得出韵达", exp_via_station and exp_via_station.get("carrier") == "韵达",
      exp_via_station)
check("驿站名不吞进正文", exp_via_station and exp_via_station.get("place") == "菜鸟驿站",
      exp_via_station)

# 4) 落账去重
with tempfile.TemporaryDirectory() as tmp:
    serve.SMS_RECORDS_FILE = Path(tmp) / "sms_records.json"
    serve._write_json_atomic = lambda p, d: Path(p).write_text(
        __import__("json").dumps(d, ensure_ascii=False), encoding="utf-8")
    a = serve._sms_ingest("95338", SMS, ts=1797000000)
    b = serve._sms_ingest("95338", SMS, ts=1797000000)
    rows = __import__("json").loads(serve.SMS_RECORDS_FILE.read_text(encoding="utf-8"))
    check("第一次落账成功", a.get("ok"), a)
    check("同一条重复不再写", not b.get("ok") and b.get("reason") == "duplicate", b)
    check("账本里有一条且带 express", len(rows) == 1 and rows[0]["express"]["pickup"] == "8-1-302", rows)

# 5) 非快递短信也落账（只是 express 为空，不建待办）
with tempfile.TemporaryDirectory() as tmp:
    serve.SMS_RECORDS_FILE = Path(tmp) / "sms_records.json"
    serve._write_json_atomic = lambda p, d: Path(p).write_text(
        __import__("json").dumps(d, ensure_ascii=False), encoding="utf-8")
    c = serve._sms_ingest("10086", "您本月流量剩余 3.2G", ts=1797000100)
    check("普通短信落账但不解析成快递", c.get("ok") and not c.get("express"), c)

# 6) 调度情境里没有下课时间了
check("DEFAULT_TASK_CONTEXT 无 class_end", "class_end" not in serve.DEFAULT_TASK_CONTEXT,
      serve.DEFAULT_TASK_CONTEXT)

print("\nALL OK" if OK else "\nHAS FAILURES")
sys.exit(0 if OK else 1)
