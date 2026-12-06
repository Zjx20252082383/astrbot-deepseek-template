# -*- coding: utf-8 -*-
"""只看结构不看内容：最近会话里 tool 消息的字段形状。"""
import json
import sqlite3
from pathlib import Path

DB = Path(r"E:\Users\zjx\Desktop\deepseek接QQ小号\data\data_v4.db")


def shape(v, depth=0):
    if isinstance(v, dict):
        return "{" + ", ".join("%s:%s" % (k, shape(x, depth + 1)) for k, x in list(v.items())[:8]) + "}"
    if isinstance(v, list):
        return "[%d×%s]" % (len(v), shape(v[0], depth + 1) if v else "-")
    if isinstance(v, str):
        return "str(%d)" % len(v)
    return type(v).__name__


def main():
    c = sqlite3.connect(str(DB))
    row = list(c.execute(
        "select content from conversations order by updated_at desc limit 1"))[0]
    msgs = json.loads(row[0])
    print("总条数", len(msgs))
    roles = {}
    for m in msgs:
        roles.setdefault(m.get("role"), []).append(m)
    for r, lst in roles.items():
        print("\nrole=%s 条数=%d" % (r, len(lst)))
        for m in lst[:3]:
            print("   keys:", list(m.keys()), "| content:", shape(m.get("content")))


if __name__ == "__main__":
    main()
