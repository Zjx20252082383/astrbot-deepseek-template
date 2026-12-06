# -*- coding: utf-8 -*-
"""验证：tools 在请求里的位置，是否决定它能被前缀缓存命中。

背景（2026-11-21 02:2x 实测）：工具集已固定成 28 个常驻、dblk=0，
但 [cache-diag] 仍只有 in_cached=1024（13.5%）。
怀疑 OpenAI 兼容层把 tools 排在 messages 之后 —— 那样 messages 一追加，
tools 整段就 miss，工具再怎么固定都没用。

做法：同一条 system、同一套（较长的）工具定义，先发一版短对话建立缓存，
再发一版"尾部追加两条"的对话，比较 prompt_cache_hit_tokens。
A 组：messages 键在前、tools 在后。
B 组：tools 键在前、messages 在后。
两组各自独立的 system 文本，互不干扰。

不打印密钥。
"""
import io
import json
import time
import urllib.request

CFG = r"E:\Users\zjx\Desktop\deepseek接QQ小号\data\cmd_config.json"
cfg = json.loads(io.open(CFG, encoding="utf-8-sig").read())
src = next(s for s in cfg["provider_sources"]
           if str(s.get("id", "")).startswith("aliyun"))
BASE = str(src["api_base"]).rstrip("/")
KEY = src["key"][0] if isinstance(src.get("key"), list) else src["key"]
MODEL = "deepseek-v4.1-flash-1017"

SYSTEM_A = "你是测试助手。下面是一段需要原样保留的规则文本：" + "规则条目。" * 380
SYSTEM_B = "你是测试助手。同样是长规则，但这一组的文本不同：" + "条款说明。" * 380

TOOLS = []
for i in range(20):
    TOOLS.append({
        "type": "function",
        "function": {
            "name": f"demo_tool_{i}",
            "description": (f"这是一个用于测试前缀缓存的示例工具 {i}。"
                            "它的描述故意写得比较长，用来模拟真实插件里工具 schema "
                            "占用的 token 量。" * 4),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "要处理的文本，随便填"},
                    "limit": {"type": "integer", "description": "返回条数上限"},
                },
                "required": ["query"],
            },
        },
    })

TURN1 = [{"role": "user", "content": "在吗"}]
TURN2 = [
    {"role": "user", "content": "在吗"},
    {"role": "assistant", "content": "在的，怎么了"},
    {"role": "user", "content": "帮我看看缓存"},
]


def call(system, messages, tools_first):
    body = {"model": MODEL, "max_tokens": 6, "temperature": 0}
    if tools_first:
        body["tools"] = TOOLS
        body["messages"] = [{"role": "system", "content": system}] + messages
    else:
        body["messages"] = [{"role": "system", "content": system}] + messages
        body["tools"] = TOOLS
    data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        BASE + "/chat/completions", data=data,
        headers={"Authorization": "Bearer " + KEY,
                 "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=90) as r:
        d = json.load(r)
    u = d.get("usage", {}) or {}
    det = u.get("prompt_tokens_details") or {}
    cached = det.get("cached_tokens")
    if cached is None:
        cached = u.get("prompt_cache_hit_tokens")
    return u.get("prompt_tokens"), cached, u


def run(tag, system, tools_first):
    p1, h1, u1 = call(system, TURN1, tools_first)
    print(f"[{tag}] 第一笔  prompt={p1}  hit={h1}  usage={u1}")
    time.sleep(12)
    p2, h2, u2 = call(system, TURN2, tools_first)
    pct = (100.0 * h2 / p2) if (p2 and h2 is not None) else 0.0
    print(f"[{tag}] 第二笔  prompt={p2}  hit={h2}  （{pct:.1f}%）")
    return h2


print("tools 键在后 / messages 键在前：")
ha = run("A", SYSTEM_A, False)
time.sleep(12)
print("tools 键在前 / messages 键在后：")
hb = run("B", SYSTEM_B, True)
print()
print(f"结论参考：A 命中 {ha}，B 命中 {hb}")
