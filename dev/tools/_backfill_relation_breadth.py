# -*- coding: utf-8 -*-
"""把广度/深度字段回填进 relation_state.json（RA_BREADTH_V1，2026-11-21）。

为什么要回填：上限闸只在有 tp/np 的行生效，存量行是空的（_r_target 对空行
返回 1.0 保护）。不回填就等于没实现；回填了 owner 才有真实的 0.84 天花板。

**必须在停服窗口执行**：运行中的 memory.py 每 5 分钟 save 一次，会用内存态
覆盖本脚本写进去的 tp/np。正确顺序是 停服 → 回填 → 启动。

用法:
    python tools\_backfill_relation_breadth.py --dry   只看不动
    python tools\_backfill_relation_breadth.py         真写（自动备份）
"""
import io
import json
import os
import shutil
import sqlite3
import sys
import time

DB = r"E:\Users\zjx\Desktop\deepseek接QQ小号\data\plugin_data\astrbot_plugin_qq_toolbox\memory_v2\transcript.db"
RS = r"E:\Users\zjx\Desktop\deepseek接QQ小号\data\plugin_data\astrbot_plugin_qq_toolbox\memory_v2\relation_state.json"
OWNER_QID = "10000001"

sys.path.insert(0, os.path.join(
    r"E:\Users\zjx\Desktop\deepseek接QQ小号\data\plugins\astrbot_plugin_shihai_behavior"))
from modules.relational import topics_of, is_self_disclosure  # noqa: E402


def gather(cur, sql, params):
    tp = {}
    np_ = 0
    n = 0
    for ts, content in cur.execute(sql, params).fetchall():
        text = str(content or "")
        n += 1
        for cls in topics_of(text):
            prev = float(tp.get(cls) or 0.0)
            if float(ts) > prev:
                tp[cls] = float(ts)
        if is_self_disclosure(text):
            np_ += 1
    return tp, np_, n


def main():
    dry = "--dry" in sys.argv
    if not os.path.exists(RS):
        print("没有 relation_state.json")
        return 1
    data = json.loads(io.open(RS, encoding="utf-8").read())
    items = data.get("items") or {}
    conn = sqlite3.connect(DB)
    cur = conn.cursor()
    changed = []
    for key, row in list(items.items()):
        key = str(key)
        if key == "owner":
            sql = ("SELECT ts, content FROM transcript WHERE sender_id=? AND "
                   "role='user' AND kind='text'")
            params = (OWNER_QID,)
        elif key.startswith("qq:"):
            sid = key[3:]
            sql = ("SELECT ts, content FROM transcript WHERE sender_id=? AND "
                   "role='user' AND kind='text' AND (group_id IS NULL OR group_id='')")
            params = (sid,)
        elif key.startswith("group:"):
            tail = key[6:]
            if "_" not in tail:
                continue
            sid, gid = tail.rsplit("_", 1)
            sql = ("SELECT ts, content FROM transcript WHERE sender_id=? AND "
                   "group_id=? AND role='user' AND kind='text'")
            params = (sid, gid)
        else:
            continue
        tp, np_, n = gather(cur, sql, params)
        if not tp and np_ <= 0:
            continue
        row["tp"] = tp
        row["np"] = np_
        row["bf"] = 1          # 标记已回填：_r_target 从这一刻起正式设闸
        changed.append((key, n, len(tp), np_, row.get("R"), row.get("notes")))
    conn.close()

    print("回填 %d 行（%s）" % (len(changed), "dry-run" if dry else "写入"))
    for key, n, ncls, np_, r, notes in changed:
        print("  %-32s 原话 %5d 条 | 类别 %d | 自述 %2d | R=%s notes=%s"
              % (key, n, ncls, np_, r, notes))
    if dry or not changed:
        return 0

    bak = RS + "_bak_rabreadth_%s" % time.strftime("%Y%m%d_%H%M%S")
    shutil.copy2(RS, bak)
    data["items"] = items
    tmp = RS + ".tmp"
    io.open(tmp, "w", encoding="utf-8").write(
        json.dumps(data, ensure_ascii=False, indent=1))
    os.replace(tmp, RS)
    print("已写入，备份:", os.path.basename(bak))
    return 0


if __name__ == "__main__":
    sys.exit(main())
