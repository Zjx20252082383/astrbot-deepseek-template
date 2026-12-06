import os
import sqlite3

for db in (r"data\data_v4.db", r"data\plugin_data\shihai\transcript.db"):
    print("==", db, os.path.getsize(db) if os.path.exists(db) else "MISSING")
    if not os.path.exists(db):
        continue
    c = sqlite3.connect(db)
    rows = c.execute("select name, sql from sqlite_master where type='table'").fetchall()
    for name, sql in rows:
        try:
            n = c.execute('select count(*) from "%s"' % name).fetchone()[0]
        except Exception:
            n = "?"
        print("  %-28s %-8s %s" % (name, n, (sql or "")[:110].replace("\n", " ")))
