# -*- coding: utf-8 -*-
"""查两件事：① freeze_gap_minutes 到底在配置的哪个路径；② 删掉上次误加的顶层键。"""
import json, os

P = r"E:\Users\zjx\Desktop\deepseek接QQ小号\data\config\astrbot_plugin_shihai_behavior_config.json"
data = json.loads(open(P, "rb").read().decode("utf-8-sig"))

def walk(obj, path=""):
    if isinstance(obj, dict):
        for k, v in obj.items():
            p = path + "." + k if path else k
            if k == "freeze_gap_minutes":
                print("找到 ->", p, "=", v)
            walk(v, p)

walk(data)
print("\n顶层键:", list(data.keys()))
print("顶层是否有误加的 freeze_gap_minutes:", "freeze_gap_minutes" in data)

if "freeze_gap_minutes" in data:
    del data["freeze_gap_minutes"]
    print("已删除顶层误加键")
    txt = json.dumps(data, ensure_ascii=False, indent=2)
    raw = open(P, "rb").read()
    if raw.startswith(b"\xef\xbb\xbf"):
        open(P, "wb").write(b"\xef\xbb\xbf" + txt.encode("utf-8"))
    else:
        open(P, "w", encoding="utf-8", newline="\n").write(txt)
    print("落盘完成，顶层键:", list(json.loads(open(P, encoding="utf-8-sig").read()).keys()))
