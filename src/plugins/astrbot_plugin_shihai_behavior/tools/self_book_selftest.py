"""自己的本子自测：她写、代码记账、到点放行。

对应 2026-12-03 鑫鑫那句话：「给我一块自己能写下'想做什么、什么时候再开口'的
地方，代码只管记账和放行」。

验的是这几条（不是"能跑起来"）：
  B1 时间写法都认，认不了的当场报错，不默默记成不定时
  B2 写下的原话原样存，代码不改写、不评价、不加"待办"两个字
  B3 没到点绝不打扰；到点摆回她眼前一次，最多摆 MAX_SURFACE 次
  B4 只摆她自己写的，不替她生话；放行≠开聊（这里只拼上下文，不发送）
  B5 收掉留痕，收掉的不会再冒出来
  B6 全是追加事件：同一个文件里能回放出 add/surface/close

跑法：python tools/self_book_selftest.py（用 SHIHAI_BOOK_DIR 指到临时目录）
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
PLUGIN = HERE.parent
sys.path.insert(0, str(PLUGIN))
os.environ["SHIHAI_BOOK_DIR"] = tempfile.mkdtemp(prefix="book_")

from modules import self_book as sb  # noqa: E402

FAIL = 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global FAIL
    print(("  [PASS] " if cond else "  [FAIL] ") + name + (f"  << {detail}" if detail else ""))
    if not cond:
        FAIL += 1


NOW = time.mktime((2026, 12, 3, 21, 5, 0, 0, 0, -1))


def main() -> int:
    print("B1 时间写法")
    cases = {
        "": (None, "不定时"),
        "22:30": (True, "当天/次日都行"),
        "明天 09:00": (True, ""),
        "后天 21:00": (True, ""),
        "+40m": (True, ""),
        "+3h": (True, ""),
        "12-05 09:00": (True, ""),
        "2026-12-06 09:00": (True, ""),
    }
    for raw, (expect, _note) in cases.items():
        try:
            due, shown = sb.parse_when(raw, now=NOW)
        except ValueError as e:
            check(f"「{raw}」不该报错", False, str(e)); continue
        if expect is None:
            check("留空 = 不定时", due is None and shown == "不定时", f"{due} {shown}")
        else:
            check(f"「{raw}」→ {shown}", due is not None and due > NOW - 1, f"{due}")
    # 已经过去的钟点顺延到明天
    d, _ = sb.parse_when("09:00", now=NOW)
    check("过了的钟点顺延到明天", time.localtime(d)[2] == 4, time.strftime("%m-%d %H:%M", time.localtime(d)))
    for bad in ("等会儿", "晚上", "12:99", "13-45"):
        try:
            sb.parse_when(bad, now=NOW)
            check(f"「{bad}」应该报错", False, "没报错")
        except ValueError as e:
            check(f"「{bad}」当场报错", True, str(e)[:30])

    print("\nB2 她写什么就存什么")
    a = sb.add("想把那次刷到的视频跟鑫鑫讲一遍，看他怎么想", when="22:30", now=NOW)
    check("写进去了，拿到 id", a.get("id", "").startswith("w"), str(a.get("id")))
    r = sb.rows()[-1]
    check("原话一字不改", r["want"] == "想把那次刷到的视频跟鑫鑫讲一遍，看他怎么想", r["want"])
    check("时间记成她说的那句", r["when_text"] == "12-03 22:30", r["when_text"])
    b = sb.add("想去翻唱一首《夏夜晚风》，但先不告诉任何人", when="", now=NOW)
    check("不定时也收（不催）", b["due"] is None, str(b["due"]))
    try:
        sb.add("", when="22:30", now=NOW)
        check("空内容该报错", False, "")
    except ValueError:
        check("空内容报错，不落一条空记录", True, "")

    print("\nB3 没到点不打扰，到点摆一次，最多两次")
    block0 = sb.render_block("reactive", now=NOW)
    check("21:05 还没到 22:30，一句话都不提", "w01" not in block0, block0[:40])
    check("不定时那条不会被当成到点", "w02" not in block0, block0[:40])
    late = NOW + 2 * 3600
    b1 = sb.render_block("reactive", now=late)
    check("22:30 之后摆出来了", "w01" in b1, b1[:60])
    check("摆出来时引用的是她原话", "想把那次刷到的视频跟鑫鑫讲一遍" in b1, b1[:80])
    check("明说不是催、可以不做", "不是待办" in b1 and "你定" in b1, b1[:80])
    b2 = sb.render_block("reactive", now=late)
    check("第二次还会摆（同一天再提醒一次）", "w01" in b2, b2[:40])
    b3 = sb.render_block("reactive", now=late)
    check("第三次不再提（不变成催办）", "w01" not in b3, b3[:40])
    check("回放里 surface 记了笔数", sb.rows()[0]["surfaced_n"] == sb.MAX_SURFACE,
          str(sb.rows()[0]["surfaced_n"]))

    print("\nB4 放行≠替她开口")
    # render_block 只拼上下文；本模块没有任何发送能力，这条用"模块里没有 send"来验
    src = (PLUGIN / "modules" / "self_book.py").read_text(encoding="utf-8")
    check("本模块不发送任何消息", "send(" not in src and "post_" not in src, "")
    check("到点那条只作为上下文出现", "【你自己本子上到点的事】" in b1, "")

    print("\nB5 收掉留痕，收掉不再冒出来")
    c = sb.close("w01", outcome="讲完了，他没嫌我啰嗦", now=late)
    check("收成功", c.get("ok") is True, str(c))
    check("再收一次会被拒", sb.close("w01", now=late).get("ok") is False, "")
    check("收掉的不再摆", "w01" not in sb.render_block("reactive", now=late + 3600), "")
    r1 = next(x for x in sb.rows() if x["id"] == "w01")
    check("状态和结局都记着", r1["status"] == "closed" and "他没嫌我啰嗦" in r1["outcome"],
          r1["outcome"])

    print("\nB6 全是追加事件，能回放")
    evs = [json.loads(l) for l in sb._p().read_text(encoding="utf-8").splitlines() if l.strip()]
    ops = [e["op"] for e in evs]
    check("三类事件都在", {"add", "surface", "close"} <= set(ops), str(ops))
    # offer（闲着有空时递给她当由头）是 12-03 与 self_drive 整合后加的第四种
    check("只有这四种事件", set(ops) <= {"add", "surface", "close", "offer"}, str(ops))
    check("add 条数 = 本子条数", ops.count("add") == len(sb.rows()), str(ops))
    print("  变量：" + sb.digest())

    print("\nB7 接线检查：三个工具都在、两条路径都摆")
    main_src = (PLUGIN / "main.py").read_text(encoding="utf-8")
    for name in ("write_wish", "read_wishes", "close_wish"):
        check(f"注册了 {name}", f'@filter.llm_tool("{name}")' in main_src, "")
    check("被动回应会摆本子", '_book_block("reactive")' in main_src, "")
    check("主动开口会摆本子", '_book_block("proactive")' in main_src, "")
    check("观测台有 /本子", '@filter.command("本子"' in main_src, "")

    print("\n" + "=" * 60)
    if FAIL:
        print(f"失败 {FAIL} 项")
        return 1
    print("全部通过。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
