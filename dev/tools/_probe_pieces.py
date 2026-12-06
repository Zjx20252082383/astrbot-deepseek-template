import json
import os
import re
import sqlite3

ROOT = r"E:\Users\zjx\Desktop\deepseek接QQ小号"
TR = os.path.join(ROOT, "data", "plugin_data", "astrbot_plugin_qq_toolbox", "memory_v2", "transcript.db")
TOOLBOX = os.path.join(ROOT, "data", "plugins", "astrbot_plugin_shihai_behavior", "modules", "toolbox.py")
MAIN = os.path.join(ROOT, "data", "plugins", "astrbot_plugin_shihai_behavior", "main.py")

print("== transcript.db")
c = sqlite3.connect(TR)
for name, sql in c.execute("select name, sql from sqlite_master where type='table'").fetchall():
    n = c.execute('select count(*) from "%s"' % name).fetchone()[0]
    print("   %-16s %6d  %s" % (name, n, (sql or "")[:90].replace("\n", " ")))

print("\n== toolbox 里的模式/配置关键词")
txt = open(TOOLBOX, encoding="utf-8").read()
for line in txt.splitlines():
    if re.search(r"mode\s*=|MODE|toolrag|pinned|core_tools|keep_dynamic|session", line):
        print("   ", line.strip()[:110])

print("\n== 工具注册标记")
m = open(MAIN, encoding="utf-8").read()
for line in m.splitlines():
    if "def llm_tool" in line:
        print("   ", line.strip()[:100])
print("   import filter from:", [l.strip() for l in m.splitlines() if l.startswith("from astrbot")][:4])
