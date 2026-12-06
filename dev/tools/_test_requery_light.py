# -*- coding: utf-8 -*-
"""2026-11-21 requery 轻量版自测（不启动 AstrBot，直接 exec 方法）。"""
import copy
import sys
import textwrap
import types
from pathlib import Path

RUNNER = Path(r"C:\Users\zjx\AppData\Local\Programs\Python\Python311\Lib\site-packages\astrbot\core\agent\runners\tool_loop_agent_runner.py")
src = RUNNER.read_text(encoding="utf-8")
PASS, FAIL = 0, []


def check(name, cond, detail=""):
    global PASS
    if cond:
        PASS += 1
        print(f"  ✅ {name}")
    else:
        FAIL.append(name)
        print(f"  ❌ {name} {detail}")


i = src.find("    REQUERY_KEEP = 4")
j = src.find("        return out", i)
check("方法在文件里", i > 0 and j > i)
body = textwrap.dedent(src[i:j + len("        return out")])

ns = {"copy": copy, "T": types.SimpleNamespace(Any=object)}
exec(body, ns)
build = ns["_build_tool_requery_context"]
print("  REQUERY_KEEP =", ns["REQUERY_KEEP"])


class R:
    REQUERY_KEEP = ns["REQUERY_KEEP"]

    def __init__(self, msgs):
        self.run_context = types.SimpleNamespace(messages=msgs)


def m(role, content="", **kw):
    d = {"role": role, "content": content}
    d.update(kw)
    return d


SYS = m("system", "你是小满" + "x" * 100)
print("T1 长历史：带全量 vs 截断")
msgs = [SYS]
for k in range(10):
    msgs.append(m("user", f"第{k}轮用户话"))
    msgs.append(m("assistant", f"第{k}轮回答", tool_calls=[{"id": f"c{k}"}]))
    msgs.append(m("tool", f"结果{k}", tool_call_id=f"c{k}"))
msgs.append(m("user", "把刚才那条评论回了"))
out = build(R(msgs), ["reply_douyin_comment"])
print("  原 messages:", len(msgs), "→ requery:", len(out))
check("条数被压到 ≤ KEEP+2", len(out) <= ns["REQUERY_KEEP"] + 2, str(len(out)))
check("首条仍是 system 且一字未改", out[0]["content"] == SYS["content"], out[0]["content"][:40])
check("system 里没有混进指令", "You have decided to call" not in out[0]["content"])
check("末条是 user 且带指令", out[-1]["role"] == "user" and "You have decided to call" in out[-1]["content"])
check("指令里有工具名", "reply_douyin_comment" in out[-1]["content"])
check("保留了最后那条用户原话", any(x.get("content") == "把刚才那条评论回了" for x in out))

print("T2 截断后不会留孤立 tool")
for x in out[1:-1]:
    if x.get("role") == "tool":
        check("tool 前必须有 assistant", out[out.index(x) - 1].get("role") == "assistant", str(x)[:60])

print("T3 没有 system 的情况")
msgs2 = [m("user", "查一下天气"), m("assistant", "好的")]
out2 = build(R(msgs2), ["get_weather_meme"])
check("无 system 时首条不是 instruction", out2[0]["content"] == "查一下天气", str(out2[0])[:50])
check("末条仍是指令", "You have decided to call" in out2[-1]["content"])
check("system 没被插入", not any(x.get("role") == "system" for x in out2))

print("T4 空历史兜底")
out3 = build(R([SYS]), ["x"])
check("只剩 system + 指令", len(out3) == 2 and out3[0]["role"] == "system", str([x["role"] for x in out3]))

print("T5 token 体量对比（模拟真实长度：每轮 150–300 字）")
long_msgs = [SYS]
for k in range(10):
    long_msgs.append(m("user", f"第{k}轮用户说了很多" + "话" * 150))
    long_msgs.append(m("assistant", "我先说一句再动手。" + "述" * 150,
                       tool_calls=[{"id": f"c{k}"}]))
    long_msgs.append(m("tool", "调用结果" + "果" * 150, tool_call_id=f"c{k}"))
out_l = build(R(long_msgs), ["reply_douyin_comment"])


def approx(ms):
    return sum(len(str(x.get("content") or "")) for x in ms)


before = approx(long_msgs)
after = approx(out_l)
print(f"  字符量 {before} → {after}（压到 {after / before:.0%}）")
check("字符量显著下降", after < before * 0.5, f"{before}->{after}")

print()
print(f"通过 {PASS} 项，失败 {len(FAIL)} 项")
sys.exit(0 if not FAIL else 1)
