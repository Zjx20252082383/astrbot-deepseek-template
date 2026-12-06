"""清掉逐字库里存量的脏行（时间锚 / 括号独白 / 孤立括号）。

先整库备份（含 -wal/-shm），再用与出口同一套规则原地清洗，最后重建 FTS。
只打印计数，不打印任何正文。
"""

import os
import shutil
import sqlite3
import sys

ROOT = r"E:\Users\zjx\Desktop\deepseek接QQ小号"
PLUG = os.path.join(ROOT, "data", "plugins", "astrbot_plugin_shihai_behavior")
DB = os.path.join(ROOT, "data", "plugin_data", "astrbot_plugin_qq_toolbox",
                  "memory_v2", "transcript.db")
sys.path.insert(0, PLUG)
from sanitize import has_contamination, sanitize_meta_lines  # noqa: E402

STAMP = "20261121_1500"


def backup():
    for suffix in ("", "-wal", "-shm"):
        src = DB + suffix
        if os.path.exists(src):
            shutil.copy2(src, "%s.bak_clean_%s%s" % (DB, STAMP, suffix))
    print("备份完成：%s.bak_clean_%s*" % (os.path.basename(DB), STAMP))


def main():
    backup()
    c = sqlite3.connect(DB)
    cols = [r[1] for r in c.execute("PRAGMA table_info(transcript)")]
    print("字段：", cols)
    col = "content" if "content" in cols else cols[-1]
    rows = c.execute('select id, "%s" from transcript' % col).fetchall()
    dirty = []
    for rid, text in rows:
        t = str(text or "")
        if has_contamination(t) or "〔" in t:
            fixed = sanitize_meta_lines(t)
            if fixed != t:
                dirty.append((rid, fixed))
    print("待清洗 %d / %d 行" % (len(dirty), len(rows)))
    if dirty:
        c.executemany('update transcript set "%s"=? where id=?' % col,
                      [(t, rid) for rid, t in dirty])
        c.commit()
        print("已更新 %d 行" % len(dirty))

    has_fts = bool(c.execute(
        "select 1 from sqlite_master where name='transcript_fts'").fetchone())
    if has_fts:
        c.execute("insert into transcript_fts(transcript_fts) values('rebuild')")
        c.commit()
        print("FTS 已重建")

    left = 0
    for rid, text in c.execute('select id, "%s" from transcript' % col):
        t = str(text or "")
        if has_contamination(t) or "〔" in t:
            left += 1
    print("清洗后仍命中脏规则的：%d 行" % left)
    c.close()


if __name__ == "__main__":
    main()
