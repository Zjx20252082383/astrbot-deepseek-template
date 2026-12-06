"""量一下运行时工具 schema 每个占多少字符，为「固定 3,000 token」选名单。"""

import json
import os

P = r"E:\Users\zjx\Desktop\deepseek接QQ小号\data\plugin_data\astrbot_plugin_shihai_behavior\runtime_tools.json"
if not os.path.exists(P):
    raise SystemExit("没有 runtime_tools.json，先让 prune_tools 落一次")

data = json.load(open(P, encoding="utf-8"))
tools = data.get("tools") or data
if isinstance(tools, dict):
    tools = list(tools.values())

rows = []
for t in tools:
    name = t.get("name") or ""
    s = json.dumps(t, ensure_ascii=False, separators=(",", ":"))
    rows.append((len(s), name))

rows.sort(reverse=True)
tot = sum(r[0] for r in rows)
print("工具数 %d，合计 %d 字符 ≈ %d token（按 2 字符/token）"
      % (len(rows), tot, tot // 2))
for ch, nm in rows:
    print("%7d  %6.0f  %s" % (ch, ch / 2, nm))

# 按名字列一遍，便于挑
print("\n按名字：")
for ch, nm in sorted(rows, key=lambda x: x[1]):
    print("%-28s %6d" % (nm, ch))
