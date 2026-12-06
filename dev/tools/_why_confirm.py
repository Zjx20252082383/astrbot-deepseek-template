"""只读诊断：她为什么老要鑫鑫确认。

三处可查：
1. 人格提示词里有没有"发之前先问/先说一声/等我确认"
2. 插件配置里有没有工具确认开关
3. 框架侧有没有 tool 确认机制

只打印命中的短行，不导出全文。
"""

import json
import os
import re
import sqlite3

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DB = os.path.join(ROOT, "data", "data_v4.db")
SCHEMA = os.path.join(ROOT, "data", "plugins",
                       "astrbot_plugin_shihai_behavior", "_conf_schema.json")

KEYS = ("确认", "先问", "先说一声", "经过我", "允许", "同意", "征得", "报备")


def persona_lines():
    c = sqlite3.connect(DB)
    row = c.execute("select persona_id, system_prompt from personas limit 1").fetchone()
    if not row:
        return
    pid, sp = row
    print("== 人格 %s，%d 字符" % (pid, len(sp or "")))
    for line in (sp or "").splitlines():
        if any(k in line for k in KEYS):
            print("   >", line.strip()[:120])


def schema_flags():
    if not os.path.exists(SCHEMA):
        print("== 没有 _conf_schema.json")
        return
    raw = json.loads(open(SCHEMA, encoding="utf-8").read())
    hits = []
    for k, v in (raw or {}).items():
        s = json.dumps(v, ensure_ascii=False)
        if any(x in s.lower() for x in ("confirm", "approve", "allow")) or "确认" in s:
            hits.append((k, str(v.get("description", ""))[:70]))
    print("== 配置项里带确认语义的：%d 个" % len(hits))
    for k, d in hits[:10]:
        print("   -", k, d)


def main_cfg():
    for p in (os.path.join(ROOT, "data", "cmd_config.json"),
              os.path.join(ROOT, "data", "config", "astrbot_config.json")):
        if not os.path.exists(p):
            continue
        raw = open(p, encoding="utf-8", errors="ignore").read()
        print("== %s 里出现 confirm 的行：" % os.path.basename(p))
        n = 0
        for line in raw.splitlines():
            if re.search(r"confirm|approve|tool_", line, re.I):
                print("   >", line.strip()[:110])
                n += 1
                if n >= 8:
                    break
        if n == 0:
            print("   （没有）")


persona_lines()
schema_flags()
main_cfg()
