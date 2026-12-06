# -*- coding: utf-8 -*-
"""修 2026-11-21 新命令里 f-string 带反斜杠的语法错误（Py3.11 不允许）。"""
import sys
from pathlib import Path

MAIN = Path(r"E:\Users\zjx\Desktop\deepseek接QQ小号\data\plugins\astrbot_plugin_shihai_behavior\main.py")

OLD = """            for i, t in enumerate(titles[:5], 1):
                lines.append(f"   {i}. {re.sub(r'\\s+', ' ', t)[:40]}")"""

NEW = """            for i, t in enumerate(titles[:5], 1):
                t2 = re.sub(r"\\s+", " ", t)[:40]
                lines.append(f"   {i}. {t2}")"""

b = MAIN.read_bytes()
bom = b.startswith(b"\xef\xbb\xbf")
text = b.decode("utf-8-sig").replace("\r\n", "\n")
if "t2 = re.sub" in text:
    print("[skip] 已修")
    sys.exit(0)
if text.count(OLD) != 1:
    print(f"[FAIL] 命中 {text.count(OLD)}")
    sys.exit(1)
MAIN.write_bytes((b"\xef\xbb\xbf" if bom else b"") + text.replace(OLD, NEW).encode("utf-8"))
print("[ok] 已修 f-string")
