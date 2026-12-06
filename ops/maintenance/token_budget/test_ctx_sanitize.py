# -*- coding: utf-8 -*-
"""ctx_sanitize 测试：结构不变、幂等、只压该压的。

外加一段"真实会话回放"：拿 data_v4.db 最近一段会话跑一遍，只打印字符统计。
"""
import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(r"E:\Users\zjx\Desktop\deepseek接QQ小号")
sys.path.insert(0, str(ROOT / "plugins" / "astrbot_plugin_shihai_behavior"))
from modules import ctx_sanitize as cs  # noqa: E402

FAILED = 0


def check(name, got, want):
    global FAILED
    ok = got == want
    print(("  PASS " if ok else "  FAIL ") + name + ("" if ok else "  got=%r want=%r" % (got, want)))
    if not ok:
        FAILED += 1


def sample():
    return [
        {"role": "user", "content": "早期用户话"},
        {"role": "assistant", "content": [{"type": "text", "text": "早期回复"}]},
        {"role": "tool", "content": "X" * 2000, "tool_call_id": "c1"},   # 要被整条省略
        {"role": "user", "content": "中期用户话"},
        {"role": "tool", "content": "Y" * 800, "tool_call_id": "c2"},    # 保留但截断
        {"role": "assistant", "content": [
            {"type": "think", "think": "想" * 300},
            {"type": "text", "text": "最终回复"},
        ]},
        {"role": "tool", "content": "Z" * 120, "tool_call_id": "c3"},    # 短的，保留原样
        {"role": "user", "content": "当前这轮问题（不能被碰）"},
    ]


def main():
    print("== 结构断言 ==")
    ctx = sample()
    out, st = cs.sanitize(ctx, keep_tool=2, tool_chars=300, think_chars=0)

    check("最后一条未变", out[-1]["content"], "当前这轮问题（不能被碰）")
    check("最早的 tool 被整条省略", out[2]["content"], cs.PLACEHOLDER)
    check("tool_call_id 保留", out[2].get("tool_call_id"), "c1")
    check("role 保留", out[2]["role"], "tool")
    check("次新 tool 被截断到 300+提示", out[4]["content"].startswith("Y" * 300), True)
    check("截断提示里有省略字数", "已截断" in out[4]["content"], True)
    check("最短的 tool 原样保留", out[6]["content"], "Z" * 120)
    tblocks = out[5]["content"]
    check("think 压成占位符", tblocks[0]["think"], cs.THINK_PLACEHOLDER)
    check("text 块未被改动", tblocks[1]["text"], "最终回复")
    check("省略条数统计", st["tool_cut"], 1)
    check("截断条数统计", st["tool_trunc"], 1)
    check("think 统计", st["think_cut"], 1)
    print("  省字符:", st["saved"])

    print("== 幂等性（第二轮再洗一次必须 0 变化）==")
    out2, st2 = cs.sanitize([dict(m) for m in out], keep_tool=2, tool_chars=300, think_chars=0)
    check("二次洗涤不再省字符", st2["saved"], 0)
    check("结果逐字相同", json.dumps(out2, ensure_ascii=False), json.dumps(out, ensure_ascii=False))

    print("== 空输入/无 tool 时不炸 ==")
    _, s3 = cs.sanitize([], keep_tool=3)
    check("空列表 saved", s3["saved"], 0)
    _, s4 = cs.sanitize([{"role": "user", "content": "hi"}], keep_tool=3)
    check("单条消息 saved", s4["saved"], 0)

    print("\n== 真实会话回放（%s）==" % (ROOT / "data" / "data_v4.db").name)
    try:
        c = sqlite3.connect(str(ROOT / "data" / "data_v4.db"))
        row = list(c.execute(
            "select content from conversations order by updated_at desc limit 1"))[0]
        msgs = json.loads(row[0])
        before = sum(len(m.get("content") or "") if isinstance(m.get("content"), str)
                     else sum(len(str(b.get("text") or b.get("think") or "")) for b in m.get("content") or []
                              if isinstance(b, dict))
                     for m in msgs)
        _o, st = cs.sanitize(msgs, keep_tool=3, tool_chars=300, think_chars=0)
        after = sum(len(m.get("content") or "") if isinstance(m.get("content"), str)
                    else sum(len(str(b.get("text") or b.get("think") or "")) for b in m.get("content") or []
                             if isinstance(b, dict))
                    for m in msgs)
        print("  消息 %d 条，字符 %d -> %d（省 %d，%.1f%%）"
              % (len(msgs), before, after, before - after,
                 100.0 * (before - after) / max(1, before)))
        print("  " + cs.describe(st))
    except Exception as e:  # noqa: BLE001
        print("  回放跳过:", type(e).__name__, e)

    print("\n结果：%s" % ("全部通过" if FAILED == 0 else "%d 项失败" % FAILED))
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
