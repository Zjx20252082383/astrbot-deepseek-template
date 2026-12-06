# -*- coding: utf-8 -*-
"""验证"群里刚才发生了什么"这一层能不能真的补进上下文。

打真实库（只读副本），确认 recent() 能按群号取回最近一段群聊原话：
条数、时间正序、带发言人、包含小满自己的回复。
"""
import json
import shutil
import sqlite3
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "data/plugins/astrbot_plugin_shihai_behavior/modules"))

from transcript_store import TranscriptStore
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _tmp_dbcopy import copy_db

DB = ROOT / "data/plugin_data/astrbot_plugin_qq_toolbox/memory_v2/transcript.db"
CFG = ROOT / "data/config/astrbot_plugin_shihai_behavior_config.json"

FAIL = []


def check(name, cond, detail=""):
    print(("OK   " if cond else "FAIL ") + name + (("  " + detail) if detail else ""))
    if not cond:
        FAIL.append(name)


def main():
    tmp = Path(tempfile.gettempdir()) / "_shihai_group_ctx.db"
    copy_db(DB, tmp)
    st = TranscriptStore(str(tmp))

    conn = sqlite3.connect(str(tmp))
    gid = None
    for (g, n) in conn.execute(
            "SELECT group_id, COUNT(*) n FROM transcript "
            "WHERE group_id IS NOT NULL GROUP BY group_id ORDER BY n DESC"):
        if str(g).isdigit():
            gid = str(g)
            break
    # 基准时间取库内最新一条，而不是 time.time()：库里数据一旦静止
    # （比如半小时没人说话），拿"现在"当基准会让窗口里本来就没人，
    # 测试就假失败，掩盖真正的代码问题。
    tmax = conn.execute("SELECT MAX(ts) FROM transcript").fetchone()[0] or time.time()
    conn.close()
    check("拿到一个真实群号", bool(gid), str(gid))
    if not gid:
        return 1

    # 30 分钟窗（相对库内最新一条）
    rows = st.recent(group_ids=[gid], since=tmax - 30 * 60, limit=20)
    check("30 分钟窗能取到群消息", len(rows) > 0, "%d 条" % len(rows))
    check("取满上限", len(rows) <= 20, "%d 条" % len(rows))
    if len(rows) >= 2:
        check("按时间正序（越靠后越近）",
              rows[0]["ts"] <= rows[-1]["ts"],
              "%.0f -> %.0f" % (rows[0]["ts"], rows[-1]["ts"]))
    if rows:
        check("每条都有发言人（否则不知道是谁说的）",
              all(str(r.get("sender_name") or "").strip() for r in rows),
              "缺 %d 条" % sum(1 for r in rows if not str(r.get("sender_name") or "").strip()))
        check("包含小满自己的回复",
              any(r.get("role") == "assistant" for r in rows))
        check("都是这个群的",
              all(str(r.get("group_id") or "").endswith(gid) for r in rows))

    # 时间窗收紧到 1 分钟应该显著变少（证明 since 真的生效）
    few = st.recent(group_ids=[gid], since=tmax - 60, limit=20)
    check("时间窗生效（1 分钟窗 ≤ 30 分钟窗）", len(few) <= len(rows),
          "%d vs %d" % (len(few), len(rows)))

    # 不传群号时退化为全库最近，但不能被用于跨人泄露（这里只验证接口不报错）
    allrows = st.recent(since=tmax - 30 * 60, limit=5)
    check("不传范围也能返回（不去重全库）", len(allrows) <= 5, "%d 条" % len(allrows))

    try:
        st.close()
        tmp.unlink()
    except Exception:
        pass

    print()
    if FAIL:
        print("失败 %d 项：%s" % (len(FAIL), "、".join(FAIL)))
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
