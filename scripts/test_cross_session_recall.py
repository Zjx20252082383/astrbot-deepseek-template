# -*- coding: utf-8 -*-
"""验证：主人在私聊里能不能取回群里的原话。

不启动 AstrBot，直接调 TranscriptStore.search 打真实库（只读），
对比"只按当前 origin"与"带上他待过的群"两种范围。
不硬编码任何 QQ 号：owner 从配置文件读，群号从库里推导。
"""
import json
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "data/plugins/astrbot_plugin_shihai_behavior/modules"))

from transcript_store import TranscriptStore

DB = ROOT / "data/plugin_data/astrbot_plugin_qq_toolbox/memory_v2/transcript.db"
CFG = ROOT / "data/config/astrbot_plugin_shihai_behavior_config.json"

FAIL = []


def check(name, cond, detail=""):
    print(("OK   " if cond else "FAIL ") + name + (("  " + detail) if detail else ""))
    if not cond:
        FAIL.append(name)


def main():
    owner = str(json.loads(CFG.read_text(encoding="utf-8-sig"))["owner_qid"])

    # 复制一份再读，避免与运行中的进程抢锁（WAL 下必须连 -wal/-shm 一起搬）
    tmp = Path(tempfile.gettempdir()) / "_shihai_transcript_copy.db"
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from _tmp_dbcopy import copy_db
    copy_db(DB, tmp)

    st = TranscriptStore(str(tmp))

    friend = f"qq:FriendMessage:{owner}"

    # 从库里推导主人待过的群号
    gids = []
    cut = None
    import sqlite3
    conn = sqlite3.connect(str(tmp))
    for (gid,) in conn.execute(
            "SELECT DISTINCT group_id FROM transcript WHERE group_id IS NOT NULL"):
        if gid:
            gids.append(str(gid))
    conn.close()

    check("库里能读到群号", bool(gids), ",".join(gids))
    check("库里存在主人的私聊记录",
          len(st.search("我", origin=friend, limit=50)) > 0)

    # 自动挑一条"只在群里出现过"的样本：取群里一条较长原话的中段做关键词，
    # 先确认它在私聊范围内确实搜不到，再看放宽后能不能取回。这样不靠手挑词。
    import sqlite3
    conn = sqlite3.connect(str(tmp))
    samples = []
    for (content,) in conn.execute(
            "SELECT content FROM transcript WHERE group_id IS NOT NULL "
            "AND role='user' AND length(content)>=8 ORDER BY ts DESC LIMIT 40"):
        text = "".join(str(content).split())
        if len(text) >= 8:
            samples.append(text[len(text) // 3: len(text) // 3 + 4])
    conn.close()

    found = None
    for kw in samples:
        if st.search(kw, origin=friend, limit=5, snippet=200):
            continue          # 私聊里也有，测不出差异
        if st.search(kw, origin=friend, group_ids=gids, limit=5, snippet=200):
            found = kw
            break

    check("找到一条只在群里出现的样本", found is not None, str(found))
    if found:
        narrow = st.search(found, origin=friend, limit=5, snippet=200)
        wide = st.search(found, origin=friend, group_ids=gids, limit=5, snippet=200)
        check("放宽前：私聊范围内看不到群里那句", len(narrow) == 0,
              "kw=%r 命中 %d" % (found, len(narrow)))
        check("放宽后：能取回群里的原话", len(wide) > 0,
              "kw=%r 命中 %d" % (found, len(wide)))
        check("取回的那条确实来自群", bool(wide[0].get("group_id")),
              "gid=%s" % wide[0].get("group_id"))
        check("带出了发言人名", bool(wide[0].get("sender_name")),
              str(wide[0].get("sender_name")))

    # 别人来问，不能被放宽（等价于不传 group_ids）
    other = st.search(found or "我", origin="qq:FriendMessage:999999",
                      limit=5, snippet=200)
    check("非主人范围不会顺带捞到群", len(other) == 0, "命中 %d" % len(other))

    try:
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
