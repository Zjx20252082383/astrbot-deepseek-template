# -*- coding: utf-8 -*-
"""把「schema 字符」与「真实调用次数」对照，输出可下架候选。

判断口径：
  · 7 天内 0 次调用 → 纯沉没成本（每次请求都随 schema 发出去，一次没被用过）
  · 调用 1~2 次但 schema 很大 → 投入产出比最差
"""
import json, re, sys
from collections import Counter

ROOT = r"E:\Users\zjx\Desktop\deepseek接QQ小号"
RT = ROOT + r"\data\plugin_data\astrbot_plugin_qq_toolbox\runtime_tools.json"
LOG = ROOT + r"\data\logs\astrbot.log"
DENY = {"uapi_misc_weather", "uapi_misc_hotboard", "uapi_misc_holiday-calendar",
        "web_search_tavily", "tavily_extract_web_page"}
# 常驻集（tool_retriever.RESIDENT_TOOLS 实测 6 个）
RESIDENT = {"post_douyin", "send_message_to_user", "create_future_task",
            "shihai_recall", "write_diary", "query_schedule"}
TOOL = re.compile(r"使用工具：([A-Za-z0-9_\-]+)，参数")

data = json.load(open(RT, encoding="utf-8"))
items = data if isinstance(data, list) else data.get("tools", [])
chars = {}
for t in items:
    n = t.get("name") or t.get("function", {}).get("name", "?")
    chars[n] = len(json.dumps(t, ensure_ascii=False))

calls = Counter()
for line in open(LOG, encoding="utf-8", errors="replace"):
    m = TOOL.search(line)
    if m:
        calls[m.group(1)] += 1
# runner 每条调用会打两行（Agent 使用工具 + 使用工具），近似折半
for k in calls:
    calls[k] = max(1, round(calls[k] / 2))

alive = {n: c for n, c in chars.items() if n not in DENY}
zero = sorted([(n, s) for n, s in alive.items() if calls.get(n, 0) == 0],
              key=lambda x: -x[1])
low = sorted([(n, s, calls[n]) for n, s in alive.items() if 0 < calls.get(n, 0) <= 2],
             key=lambda x: -x[1])

print("在册工具 %d 个（已扣下架 5 个），schema 合计 %d 字符\n" % (len(alive), sum(alive.values())))
print("=== 0 次调用（%d 个，合计 %d 字符）===" % (len(zero), sum(s for _, s in zero)))
for n, s in zero:
    tag = " [常驻]" if n in RESIDENT else ""
    print("%-32s %5d%s" % (n, s, tag))

print("\n=== 1~2 次调用（%d 个，合计 %d 字符）===" % (len(low), sum(s for _, s, _ in low)))
for n, s, c in low:
    tag = " [常驻]" if n in RESIDENT else ""
    print("%-32s %5d  调用%d%s" % (n, s, c, tag))

live_ = [(n, s, calls[n]) for n in alive if calls.get(n, 0) > 2]
print("\n=== 真在用（%d 个，合计 %d 字符）===" % (len(live_), sum(s for _, s, _ in live_)))
for n, s, c in sorted(live_, key=lambda x: -x[1]):
    print("%-32s %5d  调用%d" % (n, s, c))
print("\n潜在可省：0 次 %d + 1~2 次 %d = %d 字符/轮"
      % (sum(s for _, s in zero), sum(s for _, s, _ in low),
         sum(s for _, s in zero) + sum(s for _, s, _ in low)))
