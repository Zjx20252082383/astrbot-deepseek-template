# -*- coding: utf-8 -*-
"""回滚上一次误写的顶层 freeze_gap_minutes，并正确改到 memory 段里。

教训：_memory_cfg = self.cfg("memory", key, default)，读的是 memory 子对象；
配置里的 30 缩进 4 个空格，本来就在 memory 段内。上次脚本只加了顶层键 → 无效。
"""
import json, os, time

P = r"E:\Users\zjx\Desktop\deepseek接QQ小号\data\config\astrbot_plugin_shihai_behavior_config.json"
BAK = None
d = os.path.dirname(P)
for f in sorted(os.listdir(d), reverse=True):
    if f.startswith("astrbot_plugin_shihai_behavior_config.json.bak_"):
        BAK = os.path.join(d, f)
        break
print("使用备份还原:", os.path.basename(BAK))
raw = open(BAK, "rb").read()
bom = raw.startswith(b"\xef\xbb\xbf")
data = json.loads(raw.decode("utf-8-sig"))
print("还原后 顶层 freeze_gap_minutes =", data.get("freeze_gap_minutes"))
print("还原后 memory.freeze_gap_minutes =", data.get("memory", {}).get("freeze_gap_minutes"))

print("memory 段的键:", list(data.get("memory", {}).keys()))

if "freeze_gap_minutes" in data.get("memory", {}):
    data["memory"]["freeze_gap_minutes"] = 60
    print("改 -> memory.freeze_gap_minutes = 60")
else:
    raise SystemExit("memory 段里没有这个键，先别写")

txt = json.dumps(data, ensure_ascii=False, indent=2)
if bom:
    open(P, "wb").write(b"\xef\xbb\xbf" + txt.encode("utf-8"))
else:
    open(P, "w", encoding="utf-8", newline="\n").write(txt)

chk = json.loads(open(P, encoding="utf-8-sig").read())
print("落盘确认: memory.freeze_gap_minutes =", chk["memory"]["freeze_gap_minutes"],
      "| 顶层残留 =", chk.get("freeze_gap_minutes"))
