import json
import os
import re

ROOT = r"E:\Users\zjx\Desktop\deepseek接QQ小号"
TB = os.path.join(ROOT, "data", "plugins", "astrbot_plugin_shihai_behavior", "modules", "toolbox.py")
src = open(TB, encoding="utf-8").read()

m = re.search(r"CORE_TOOLS\s*=\s*[\{\[]([\s\S]*?)[\}\]]\s*\n", src)
print("== CORE_TOOLS 定义")
if m:
    seg = m.group(0)
    print(seg[:1200])
else:
    print("   未找到，改用 grep")

for line in src.splitlines():
    if "CORE_TOOLS" in line and "=" in line:
        print("   >", line.strip()[:140])

print("\n== toolrag_mode 读取实现")
i = src.find("def _toolrag_mode")
print(src[i:i+700])
