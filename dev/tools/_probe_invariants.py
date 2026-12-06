"""SBP-1 不变式探针（附录 F 的 D7 / 第 8.9 节）。

只读检查，不改任何数据。输出 PASS / WARN / SKIP，末尾给通过数。
用法：python tools/_probe_invariants.py
"""

import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PLUG = os.path.join(ROOT, "data", "plugins", "astrbot_plugin_shihai_behavior")
sys.path.insert(0, PLUG)

from scene_registry import load_registry, rebuild_index  # noqa: E402

DATA = os.path.join(ROOT, "data", "plugin_data", "shihai")
SCENES = os.path.join(DATA, "group_scenes.json")
EVENTS = os.path.join(DATA, "scene_events.jsonl")
PEOPLE = os.path.join(DATA, "known_people_learned.json")
AUDIT = os.path.join(DATA, "group_audit.jsonl")
COOLDOWN = os.path.join(DATA, "group_msg_state.json")
FACTS = os.path.join(ROOT, "data", "plugin_data", "astrbot_plugin_qq_toolbox", "memory_v2", "fact.json")

results = []


def rec(no, name, state, detail=""):
    results.append((no, name, state, detail))
    print("  %-5s %-2s %-30s %s" % (state, no, name, detail))


def read_json(p, default=None):
    if not os.path.exists(p):
        return default
    try:
        with open(p, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        return {"__error__": str(e)}


def main():
    print("SBP 不变式探针\n")
    R = load_registry(SCENES)
    if not R.get("scenes"):
        rec("I0", "注册表存在", "FAIL", "未找到 %s" % SCENES)
        summary()
        return

    # 1 版本单调（本次只读校验基础一致性）
    ver = R.get("version", 0)
    rec("I1", "注册表版本有效", "PASS" if ver >= 1 else "FAIL", "version=%s" % ver)

    # 2 主表与索引一致
    bad = []
    for a, gid in (R.get("index", {}).get("by_alias") or {}).items():
        if gid not in R["scenes"]:
            bad.append("%s→%s(不存在)" % (a, gid))
        elif a not in (R["scenes"][gid].get("aliases") or []):
            bad.append("%s→%s(别名不在表)" % (a, gid))
    R2 = json.loads(json.dumps(R))
    rebuild_index(R2)
    if R2["index"] != R.get("index") or R2["conflicts"] != R.get("conflicts"):
        bad.append("索引与主表不一致（重建后不同）")
    rec("I2", "索引与主表一致", "PASS" if not bad else "FAIL", "; ".join(bad[:4]))

    # 3 别名包含全部历史名（对比事件流）
    hist = {}
    if os.path.exists(EVENTS):
        with open(EVENTS, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    ev = json.loads(line)
                except Exception:
                    continue
                hist.setdefault(str(ev.get("id")), []).append(ev.get("new"))
    miss = []
    for gid, names in hist.items():
        S = R["scenes"].get(gid)
        if not S:
            miss.append("%s 不在注册表" % gid)
            continue
        for n in names[:-1]:
            if n and n != S.get("name") and n not in (S.get("aliases") or []):
                miss.append("%s 缺历史名 %s" % (gid, n))
    rec("I4", "别名闭包含历史名", "PASS" if not miss else "FAIL", "; ".join(miss[:3]))

    # 4 成员与反向索引一致
    bad = []
    for gid, S in R["scenes"].items():
        for m in S.get("members", []) or []:
            if gid not in (R["index"]["by_member"].get(str(m)) or []):
                bad.append("%s 的成员 %s 反查失败" % (gid, m))
    rec("B1", "成员双向索引", "PASS" if not bad else "FAIL", "; ".join(bad[:3]))

    # 5/6 人物册证据等级
    P = read_json(PEOPLE, {})
    if isinstance(P, dict) and "__error__" not in P:
        own_rank = os.environ.get("SB_OWNER_QID", "10000001")
        bad, infer = [], []
        for qid, v in P.items():
            if isinstance(v, dict):
                if v.get("witness") == "model-inferred" and str(qid) == own_rank:
                    infer.append(qid)
            else:
                # 旧格式：值是名字数组，无 witness 字段
                if str(qid) == own_rank:
                    infer.append("%s(旧格式无witness)" % qid)
        rec("P1", "owner 条目无模型写入", "PASS" if not infer else "WARN", "; ".join(infer))
        rec("P2", "人物册可解析", "PASS" if not bad else "WARN", "")
    else:
        rec("P1", "owner 条目无模型写入", "SKIP", "人物册不可读")

    # 7 审计流无未验证发送
    if os.path.exists(AUDIT):
        n_bad = 0
        n_all = 0
        with open(AUDIT, "r", encoding="utf-8") as f:
            for line in f:
                if not line.strip():
                    continue
                n_all += 1
                try:
                    row = json.loads(line)
                except Exception:
                    continue
                if row.get("verified_by") and row.get("verified_by") != "roster-lookup":
                    n_bad += 1
        rec("I5", "外发均经查表", "PASS" if n_bad == 0 else "FAIL", "%d/%d 未验证" % (n_bad, n_all))
    else:
        rec("I5", "外发均经查表", "SKIP", "审计流尚未产生（未接线）")

    # 8 记忆作用域
    F = read_json(FACTS, None)
    if F is None:
        rec("S1", "记忆带场景作用域", "SKIP", "fact.json 不可读")
    else:
        items = F if isinstance(F, list) else list((F.get("facts") or {}).values())
        n = len(items)
        if n == 0:
            rec("S1", "记忆带场景作用域", "SKIP", "空库")
        else:
            def has_scene(it):
                if not isinstance(it, dict):
                    return False
                sc = it.get("scope")
                if isinstance(sc, dict):
                    return bool(sc.get("scene"))
                if isinstance(sc, str):
                    return sc.startswith("group:") or sc.startswith("private:")
                return False

            with_scene = sum(1 for it in items if has_scene(it))
            has_vis = sum(1 for it in items if isinstance(it, dict) and it.get("scope"))
            rec("S1", "记忆带场景作用域", "PASS" if with_scene == n else "WARN",
                "%d/%d 条有场景维度（%d 条仅有可见性，D8 待执行）" % (with_scene, n, has_vis))

    # 9 冷却状态按群独立
    C = read_json(COOLDOWN, {})
    if isinstance(C, dict) and "__error__" not in C:
        keys = list(C.keys())
        ok = ("by_group" in C) or all(k.isdigit() for k in keys) or not keys
        rec("Q1", "冷却无跨群污染", "PASS" if ok else "FAIL", "keys=%s" % keys[:4])
    else:
        rec("Q1", "冷却无跨群污染", "SKIP", "状态文件不可读")

    summary()


def summary():
    p = sum(1 for r in results if r[2] == "PASS")
    f = sum(1 for r in results if r[2] == "FAIL")
    w = sum(1 for r in results if r[2] == "WARN")
    s = sum(1 for r in results if r[2] == "SKIP")
    print("\n通过 %d / 失败 %d / 待接入 %d / 跳过 %d" % (p, f, w, s))
    if f == 0:
        print("可以接线（无硬失败）")
    else:
        print("存在硬失败，先修再接线")
    sys.exit(0 if f == 0 else 1)


if __name__ == "__main__":
    main()
