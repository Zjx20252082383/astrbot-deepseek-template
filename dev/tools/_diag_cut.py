# -*- coding: utf-8 -*-
from pathlib import Path

f = Path(r"E:\Users\zjx\Desktop\deepseek接QQ小号\data\plugins\astrbot_plugin_shihai_behavior\draw.py")
lines = f.read_text(encoding="utf-8").split("\n")
print("总行数", len(lines))
print("文件尾", repr(lines[-2:]))
for pat in ("# 发布口令闸门", "我再点发送", "_is_go_ahead", "NO_CONFIRM_V3"):
    idx = [i + 1 for i, l in enumerate(lines) if pat in l]
    print(f"{pat!r} -> {idx}")
