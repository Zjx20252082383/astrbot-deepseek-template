# -*- coding: utf-8 -*-
"""列出当前下发到模型的全部工具：名称、schema 字符、来源插件、是否常驻/已下架。"""
import json, os, sys, re

ROOT = r"E:\Users\zjx\Desktop\deepseek接QQ小号"
RT = os.path.join(ROOT, r"data\plugin_data\astrbot_plugin_qq_toolbox\runtime_tools.json")

DENY = {"uapi_misc_weather", "uapi_misc_hotboard", "uapi_misc_holiday-calendar",
        "web_search_tavily", "tavily_extract_web_page"}

def main():
    data = json.load(open(RT, encoding="utf-8"))
    items = data if isinstance(data, list) else data.get("tools", [])
    rows = []
    for t in items:
        name = t.get("name") or t.get("function", {}).get("name", "?")
        desc = (t.get("description") or "")
        schema = len(json.dumps(t, ensure_ascii=False))
        rows.append((name, schema, len(desc), desc[:60].replace("\n", " ")))
    rows.sort(key=lambda r: -r[1])
    print("总工具 %d，schema 合计 %d 字符" % (len(rows), sum(r[1] for r in rows)))
    print("%-34s %7s %6s %s" % ("name", "chars", "desc", "首句"))
    for n, s, d, p in rows:
        mark = " [已下架]" if n in DENY else ""
        print("%-34s %7d %6d %s%s" % (n, s, d, p, mark))

if __name__ == "__main__":
    main()
