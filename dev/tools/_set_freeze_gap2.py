# -*- coding: utf-8 -*-
"""把 memory.consolidate.freeze_gap_minutes 30 → 60（这是 cfg() 递归能找到的真实位置）。"""
import json, os, shutil, time

P = r"E:\Users\zjx\Desktop\deepseek接QQ小号\data\config\astrbot_plugin_shihai_behavior_config.json"
raw = open(P, "rb").read()
bom = raw.startswith(b"\xef\xbb\xbf")
data = json.loads(raw.decode("utf-8-sig"))

con = data["memory"]["consolidate"]
print("原值:", con.get("freeze_gap_minutes"))

bak = P + ".bak2_" + time.strftime("%Y%m%d_%H%M%S")
shutil.copy2(P, bak)
con["freeze_gap_minutes"] = 60

txt = json.dumps(data, ensure_ascii=False, indent=2)
if bom:
    open(P, "wb").write(b"\xef\xbb\xbf" + txt.encode("utf-8"))
else:
    open(P, "w", encoding="utf-8", newline="\n").write(txt)

chk = json.loads(open(P, encoding="utf-8-sig").read())
print("新值:", chk["memory"]["consolidate"]["freeze_gap_minutes"], "| BOM:", bom)
print("consolidate 段:", chk["memory"]["consolidate"])
