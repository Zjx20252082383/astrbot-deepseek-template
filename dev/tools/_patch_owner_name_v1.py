# -*- coding: utf-8 -*-
"""补两处身份信息：
1) 人设里写上鑫鑫本名（persona_base 每次都热读文件，改完即时生效）
2) 熟人名单里那条把 owner 记成「（家人A） / 弟弟」的脏数据删掉
"""
import json
import shutil
import time
from pathlib import Path

PROJ = Path(r"E:\Users\zjx\Desktop\deepseek接QQ小号")
TS = time.strftime("%Y%m%d_%H%M%S")

# ---------- 1. 人设 ----------
pf = PROJ / "data" / "config" / "shihai_persona.local.json"
raw = pf.read_bytes()
text = raw.decode("utf-8-sig")
data = json.loads(text)
pb = str(data.get("persona_base") or "")
if "（本人）" in pb:
    print("人设已含本名，跳过")
else:
    shutil.copy2(pf, pf.with_name(pf.name + "_bak_name_" + TS))
    anchor = "你叫小满"
    ins = "鑫鑫的大名叫（本人），你平时只叫鑫鑫，他问起才说全名。"
    if anchor in pb:
        pb = pb.replace(anchor, ins + anchor, 1)
    else:
        pb = ins + pb
    data["persona_base"] = pb
    pf.write_bytes(("\ufeff" + json.dumps(data, ensure_ascii=False, indent=2)).encode("utf-8"))
    print("人设已插入本名，前 80 字：", data["persona_base"][:80])

# ---------- 2. 名单 ----------
kf = PROJ / "data" / "plugin_data" / "shihai" / "known_people_learned.json"
people = json.loads(kf.read_text(encoding="utf-8"))
owner = "10000001"
if owner in people:
    shutil.copy2(kf, kf.with_name(kf.name + "_bak_" + TS))
    print("删除 owner 脏条目：", people.pop(owner))
    kf.write_text(json.dumps(people, ensure_ascii=False, indent=1), encoding="utf-8")
    print("名单现为：", json.dumps(people, ensure_ascii=False))
else:
    print("名单里没有 owner 条目")

# ---------- 3. 自检 ----------
data2 = json.loads(pf.read_bytes().decode("utf-8-sig"))
print("回读人设含本名:", "（本人）" in data2["persona_base"])
print("回读名单条目数:", len(json.loads(kf.read_text(encoding="utf-8"))))
