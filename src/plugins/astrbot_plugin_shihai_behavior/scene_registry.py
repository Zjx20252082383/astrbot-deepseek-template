"""SBP-1 场景注册表数据层（第 5 章 / 附录 A）。

职责：读写、原子替换、改名折叠、索引重建、渲染标签。
不做：网络拉取（由调用方传数据）、日志（由 main 打）。

纪律：
- 先加别名、后改名字（顺序反了中间态会丢名字）。
- 来源等级仲裁：等级低的来源不覆盖高等级名字，只更新 ts。
- aliases 只增不减（I4）。
"""

import json
import re
import unicodedata
import os
from datetime import datetime

SRC_RANK = {"bootstrap": 0, "protocol-cache": 1, "event": 2, "user-stated": 3}
DEFAULT_FILE = "group_scenes.json"
DEFAULT_EVENTS = "scene_events.jsonl"


def now_iso():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def new_registry():
    return {
        "schema": "sbp.scene-registry",
        "version": 0,
        "generated_at": now_iso(),
        "scenes": {},
        "index": {"by_alias": {}, "by_member": {}},
        "conflicts": {},
    }


def load_registry(path):
    if not path or not os.path.exists(path):
        return new_registry()
    try:
        with open(path, "r", encoding="utf-8") as f:
            R = json.load(f)
    except Exception:
        return new_registry()
    R.setdefault("scenes", {})
    R.setdefault("index", {"by_alias": {}, "by_member": {}})
    R.setdefault("conflicts", {})
    R.setdefault("version", 0)
    return R


def save_registry(path, R):
    """原子替换：写 tmp 再 os.replace（同卷原子）。"""
    R["version"] = int(R.get("version", 0)) + 1
    R["generated_at"] = now_iso()
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(R, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)
    return R


def rebuild_index(R):
    """主表 → 索引，同时算冲突别名。"""
    by_alias, by_member, conflicts = {}, {}, {}
    for gid, S in R.get("scenes", {}).items():
        for a in S.get("aliases", []) or []:
            if a in by_alias and by_alias[a] != gid:
                conflicts.setdefault(a, sorted({by_alias[a], gid}))
            else:
                by_alias[a] = gid
        for m in S.get("members", []) or []:
            by_member.setdefault(str(m), []).append(gid)
    R["index"] = {"by_alias": by_alias, "by_member": by_member}
    R["conflicts"] = conflicts
    return R


def upsert_scene(R, gid, name=None, members=None, member_names=None,
                 role=None, kind="group", name_source="event", size=None):
    """新建或更新一个场景。"""
    gid = str(gid)
    S = R["scenes"].setdefault(gid, {
        "kind": kind, "name": "", "name_source": "bootstrap", "name_ts": 0,
        "aliases": [], "members": [], "member_names": {}, "role": "未定义",
        "size": 0, "last_active": 0, "active": True,
    })
    if name:
        S["name"] = name
        S["name_source"] = name_source
        S["name_ts"] = 0
    if members is not None:
        S["members"] = [str(m) for m in members]
        S["size"] = len(S["members"])
    if member_names:
        S["member_names"] = {str(k): v for k, v in member_names.items()}
    if role:
        S["role"] = role
    if size is not None:
        S["size"] = int(size)
    return S


def apply_rename(R, gid, new_name, src="user-stated", ts=0):
    """改名折叠的核心操作。返回 (R, changed)。"""
    gid = str(gid)
    S = R.get("scenes", {}).get(gid)
    if not S:
        return R, False
    old = S.get("name", "")
    if old and norm_eq(old, new_name):
        S["name_ts"] = ts or S.get("name_ts", 0)
        return R, False

    # 来源等级仲裁：低等级不覆盖高等级
    cur_rank = SRC_RANK.get(S.get("name_source", "bootstrap"), 0)
    new_rank = SRC_RANK.get(src, 0)
    if new_rank < cur_rank:
        S["name_ts"] = ts or S.get("name_ts", 0)
        return R, False

    # 先加别名（I4），再改名字
    if old and old not in S.get("aliases", []):
        S.setdefault("aliases", []).append(old)
        R = rebuild_index(R)
    S["name"] = new_name
    S["name_source"] = src
    S["name_ts"] = ts or 0
    R = rebuild_index(R)
    return R, True


def norm_eq(a, b):
    return norm(a) == norm(b)


def append_event(path, gid, new_name, src, ts=None):
    ev = {
        "ts": int(ts if ts is not None else 0),
        "iso": now_iso(),
        "id": str(gid),
        "new": new_name,
        "src": src,
    }
    with open(path, "a", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(ev, ensure_ascii=False) + "\n")
    return ev


def fold_events(events):
    """把事件流折叠成 {gid: {name, aliases}}。"""
    acc = {}
    for ev in events:
        gid = str(ev.get("id"))
        new = ev.get("new", "")
        a = acc.setdefault(gid, {"name": "", "aliases": [], "name_source": "bootstrap", "ts": 0})
        if new and new != a["name"]:
            if a["name"] and a["name"] not in a["aliases"]:
                a["aliases"].append(a["name"])
            a["name"] = new
            a["name_source"] = ev.get("src", "bootstrap")
            a["ts"] = ev.get("ts", 0)
    return acc


def render_label(R, gid, with_tag=True):
    """渲染成「名（号）」，名字来源不可靠时加标记。"""
    S = R.get("scenes", {}).get(str(gid))
    if not S:
        return "未知群（%s）" % gid
    name = S.get("name") or "未命名"
    flag = ""
    if S.get("name_source") in ("protocol-cache", "bootstrap") and with_tag:
        flag = "，名字未确认"
    return "%s（%s%s）" % (name, gid, flag)


def tallies(R):
    """自检用：返回几个统计量。"""
    scenes = R.get("scenes", {})
    return {
        "count": len(scenes),
        "members": sum(len(S.get("members", []) or []) for S in scenes.values()),
        "aliases": sum(len(S.get("aliases", []) or []) for S in scenes.values()),
        "conflicts": len(R.get("conflicts", {}) or {}),
        "version": R.get("version", 0),
    }


# =============================================================================
# 寻址层（原 scene_resolve.py，2026-12-04 并入本文件）
#
# 五段匹配、查不到就弃权（I5）。和上面的注册表读写是同一套场景数据的两半：
# 一个管存（registry），一个管按人说出的名字找回 gid（resolve）。
# 合并前 norm_eq 还要在函数体里跨文件 import 一次，绕的是自己的数据层。
# =============================================================================

# 尾部装饰：全角/半角括号内容、（N人）、[N人]
_TAIL_DECOR = re.compile(r"[（(\[][^（()）\[\]]*[)）\]]\s*$")
_SPACES = re.compile(r"\s+")


def norm(s):
    """归一化：全角转半角、剥尾部装饰、压缩空白、去首尾空格。

    不做大小写折叠（中文无意义）、不做拼音、不做编辑距离（违反 I5）。
    """
    if s is None:
        return ""
    t = unicodedata.normalize("NFKC", str(s))
    t = t.strip()
    # 允许多层装饰，最多剥两层
    for _ in range(2):
        new = _TAIL_DECOR.sub("", t).strip()
        if new == t:
            break
        t = new
    t = _SPACES.sub(" ", t).strip()
    return t


def _ok(gid, name, via):
    return {"ok": True, "id": gid, "name": name, "via": via}


def _fail(reason, candidates=None):
    return {"ok": False, "reason": reason, "candidates": candidates or []}


def resolve(raw, R):
    """把用户/模型给的指称解析为群号。

    返回 dict：
      {"ok": True,  "id", "name", "via"}   via ∈ id-direct / name-exact / alias
      {"ok": False, "reason", "candidates"} reason ∈ empty / unknown / ambiguous
    """
    scenes = R.get("scenes", {}) if isinstance(R, dict) else {}
    s = norm(raw)
    if not s:
        return _fail("empty")

    # ① 群号直通
    if s.isdigit() and s in scenes:
        return _ok(s, scenes[s].get("name", ""), "id-direct")

    # ② 当前真名精确命中
    hits = [gid for gid, S in scenes.items() if norm(S.get("name", "")) == s]
    if len(hits) == 1:
        return _ok(hits[0], scenes[hits[0]].get("name", ""), "name-exact")
    if len(hits) > 1:
        return _fail("ambiguous", hits)

    # ③ 别名闭包命中（曾用名 + 人工登记）
    hits = []
    for gid, S in scenes.items():
        for a in S.get("aliases", []) or []:
            if norm(a) == s:
                hits.append(gid)
                break
    if len(hits) == 1:
        return _ok(hits[0], scenes[hits[0]].get("name", ""), "alias")
    if len(hits) > 1:
        return _fail("ambiguous", hits)

    # ④ 冲突表直通歧义
    conflicts = R.get("conflicts", {}) if isinstance(R, dict) else {}
    if s in conflicts:
        return _fail("ambiguous", list(conflicts[s]))

    # ⑤ 弃权（无兜底）
    return _fail("unknown")


def _display_name(S):
    name = S.get("name", "") or ""
    src = S.get("name_source", "")
    if src in ("protocol-cache", "bootstrap"):
        return name + "（名字未确认）"
    return name


def render_list(R, header="哪个群？写群名或群号都行，现在是这 %d 个："):
    """生成弃权清单文案（第 5.6 节六条硬规则）。

    - 第一行必须问
    - 每行含群号
    - 顺序稳定（按注册表写入顺序）
    - 不超过 5 行
    - 名字可能过期时打标记
    """
    scenes = R.get("scenes", {}) if isinstance(R, dict) else {}
    items = [(gid, S) for gid, S in scenes.items() if S.get("active", True)]
    if not items:
        return "我这边现在一个群都记不到，你先把我拉进群或者说个群号？"
    lines = [header % len(items)]
    for gid, S in items:
        lines.append("- %s（%s）" % (_display_name(S), gid))
    if len(lines) - 1 > 5:
        lines = lines[:6]
    return "\n".join(lines)


def is_group_id(s):
    """粗判群号：6–10 位纯数字。"""
    t = norm(s)
    return t.isdigit() and 6 <= len(t) <= 10
