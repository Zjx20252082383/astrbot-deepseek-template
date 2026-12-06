# -*- coding: utf-8 -*-
"""看清历史块：最近 49 条消息各自的字符构成（role / content / 前缀 / 工具结果）。"""
import json
import sqlite3
from pathlib import Path

DB = Path(r"E:\Users\zjx\Desktop\deepseek接QQ小号\data\data_v4.db")


def main():
    c = sqlite3.connect(str(DB))
    tables = [r[0] for r in c.execute("select name from sqlite_master where type='table'")]
    print("表:", tables)
    for t in tables:
        if any(k in t.lower() for k in ("conversation", "message", "chat", "history")):
            cols = [x[1] for x in c.execute("pragma table_info(%s)" % t)]
            print("\n== %s 列: %s" % (t, cols))
            try:
                n = c.execute("select count(*) from %s" % t).fetchone()[0]
                print("   行数:", n)
            except Exception as e:
                print("   计数失败", e)


if __name__ == "__main__":
    main()
