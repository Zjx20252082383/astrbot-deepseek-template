import glob
import os
import sqlite3

DB = r"data\data_v4.db"
c = sqlite3.connect(DB)
for t in ("platform_stats", "conversations", "personas", "platform_message_history"):
    print("==", t)
    for r in c.execute('PRAGMA table_info("%s")' % t):
        print("   ", r[1], r[2])
    print("   sample:", [str(x)[:60] for x in (c.execute('select * from "%s" limit 1' % t).fetchone() or [])])

print("== dbs on disk")
for p in glob.glob(r"data\**\*.db", recursive=True):
    print("   %10d  %s" % (os.path.getsize(p), p))
print("== logs")
for p in sorted(glob.glob(r"data\logs\*"), key=lambda x: -os.path.getsize(x))[:8]:
    print("   %10d  %s" % (os.path.getsize(p), p))
