"""一次性：从协议端初始化场景注册表（附录 F 的 D1）。

只读协议端 SQLite（连同 -wal/-shm 复制到临时目录再读，避免锁竞争）。
群名来源：用户亲口的新名（user-stated）> 协议缓存（protocol-cache）。
旧名进 aliases（I4）。
"""

import os
import shutil
import sqlite3
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "data", "plugins", "astrbot_plugin_shihai_behavior"))

from scene_registry import (  # noqa: E402
    append_event, load_registry, new_registry, rebuild_index, save_registry, upsert_scene,
)

PROTO_DIR = os.path.join(ROOT, "snowluma", "data", "10000002")
DATA_DIR = os.path.join(ROOT, "data", "plugin_data", "shihai")
SCENES_FILE = os.path.join(DATA_DIR, "group_scenes.json")
EVENTS_FILE = os.path.join(DATA_DIR, "scene_events.jsonl")

# 用户 2026-11-21 亲口说的新名（user-stated）
USER_NAMES = {
    "900000002": "软创赛2027",
    "900000001": "家人群",
}
# 角色标签
ROLES = {
    "900000002": "参赛者",
    "900000001": "家人",
    "900000003": "未定义",
}
# 人工别名（用户口语，只在用户明确用过时登记）
MANUAL_ALIASES = {
    "900000001": ["姐弟群"],
    "900000002": ["队员群"],
}


def read_protocol():
    td = tempfile.mkdtemp()
    base = os.path.join(PROTO_DIR, "snowluma_identity.db")
    for suf in ("", "-wal", "-shm"):
        src = base + suf
        if os.path.exists(src):
            shutil.copy2(src, os.path.join(td, "snowluma_identity.db" + suf))
    con = sqlite3.connect(os.path.join(td, "snowluma_identity.db"))
    groups = {}
    for gid, name, remark, cnt, updated in con.execute(
        "select group_id, group_name, remark, member_count, updated_at from groups"
    ):
        groups[str(gid)] = {"name": name, "remark": remark, "count": cnt, "updated": updated}
    members = {}
    for gid, uin, nickname, card, role in con.execute(
        "select group_id, uin, nickname, card, role from group_members where active=1"
    ):
        members.setdefault(str(gid), {})[str(uin)] = card or nickname or ""
    con.close()
    shutil.rmtree(td, ignore_errors=True)
    return groups, members


def main():
    groups, members = read_protocol()
    R = new_registry()
    for gid, g in groups.items():
        new_name = USER_NAMES.get(gid)
        src = "user-stated" if new_name else "protocol-cache"
        name = new_name or g["name"]
        upsert_scene(
            R, gid, name=name, members=list(members.get(gid, {}).keys()),
            member_names=members.get(gid, {}), role=ROLES.get(gid, "未定义"),
            name_source=src, size=g["count"],
        )
        S = R["scenes"][gid]
        # 旧名进别名
        if g["name"] and g["name"] != name:
            S["aliases"].append(g["name"])
        for a in MANUAL_ALIASES.get(gid, []):
            if a not in S["aliases"]:
                S["aliases"].append(a)
        S["name_ts"] = g["updated"] if src == "protocol-cache" else 1795237300
    rebuild_index(R)

    os.makedirs(DATA_DIR, exist_ok=True)
    # 事件流：先清空再写一遍初始事件（初始化脚本可重复跑）
    if os.path.exists(EVENTS_FILE):
        os.remove(EVENTS_FILE)
    for gid, S in R["scenes"].items():
        append_event(EVENTS_FILE, gid, S["name"], S["name_source"], S["name_ts"])

    save_registry(SCENES_FILE, R)

    print("已写入：", SCENES_FILE)
    print("版本：", R["version"], "场景数：", len(R["scenes"]))
    for gid, S in R["scenes"].items():
        print("  %s  name=%s  src=%s  members=%d  aliases=%s" % (
            gid, S["name"], S["name_source"], len(S["members"]), S["aliases"]))


if __name__ == "__main__":
    main()
