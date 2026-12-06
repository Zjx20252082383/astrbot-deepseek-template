# -*- coding: utf-8 -*-
"""夜间保温复习 —— 只读探针（不写库、不重启、不动意愿格）。

用法：
    python tools/_probe_night_review.py            # 用默认 memory_v2 路径
    python tools/_probe_night_review.py --base D:\path\to\memory_v2
    python tools/_probe_night_review.py --top 5    # 多看几条

它回答一个问题：今晚若只复习 3 条，该挑哪 3 条、为什么、复习完能多撑几天。

判据（与 memory.py 同一套常数，不另造公式）：
    事实层 strength = weight      0.30 是 MIN_FACT_SCORE，这里当"还撑得住吗"的参考线
    情景层 strength = a           0.35 是 MIN_EVENT_SCORE，同上
    S  = (1+2*imp)*(1+1.5*min(recalls,12))          事实
    S  = 上式 *(1+2*peak_u)                          情景
    alpha = ln2/(半衰期*24h) / S                     （15/90/30 天）
    days_left = ln(strength/门槛) / alpha / 24       「还有几天掉出去」

注意：weight/a 只是排序项，不是硬门 —— 字面重合 (overlap*2.0) 足够时，
低权重条目仍可能被捞回。所以这里的门槛只当"强度刻度"用，不当过滤器。

为什么不按 R 挑：retention() 用的是 last_update_ts，而每个 tick 的 decay_to()
都会把 last_update_ts 刷成 now，所以运行时算出来的 R 恒等于 1.0 ——
本次实测 471 条存活事实、151 条可用事件，R 的最小值与均值都是 1.0000。
真正随时间变的是 weight / a 这两个"强度"字段。
"""
from __future__ import annotations

import argparse
import json
import math
import time
from pathlib import Path

ALPHA_FACT_NORMAL = math.log(2.0) / (15 * 24)
ALPHA_FACT_CORE = math.log(2.0) / (90 * 24)
ALPHA_EVENT = math.log(2.0) / (30 * 24)
IMP_BETA = 2.0
STAB_EMO_ALPHA = 2.0
STAB_RECALL_BETA = 1.5
STAB_RECALL_MAX = 12
MIN_FACT_SCORE = 0.30
MIN_EVENT_SCORE = 0.35

# 探针自己的挑选阈值（可调）
IMP_MIN = 0.6
DAYS_MIN = 1.0
DAYS_MAX = 15.0
QUIET_DAYS = 3
BOOST_DELTA = 0.08


def as_float(x):
    try:
        return float(x or 0)
    except Exception:
        return 0.0


def as_int(x):
    try:
        return int(x or 0)
    except Exception:
        return 0


def stability_fact(it):
    imp = min(1.0, max(0.0, as_float(it.get("imp"))))
    n = min(STAB_RECALL_MAX, max(0, as_int(it.get("recalls"))))
    return (1.0 + IMP_BETA * imp) * (1.0 + STAB_RECALL_BETA * n)


def stability_event(it):
    imp = min(1.0, max(0.0, as_float(it.get("imp"))))
    e_v = min(1.0, max(0.0, as_float(it.get("peak_u"))))
    n = min(STAB_RECALL_MAX, max(0, as_int(it.get("recalls"))))
    return ((1.0 + IMP_BETA * imp)
            * (1.0 + STAB_EMO_ALPHA * e_v)
            * (1.0 + STAB_RECALL_BETA * n))


def alpha_fact(it, s):
    base = ALPHA_FACT_CORE if it.get("is_core") else ALPHA_FACT_NORMAL
    return base / s


def alpha_event(it, s):
    return ALPHA_EVENT / s


def days_left(strength, thr, alpha_h):
    if strength <= thr or alpha_h <= 0:
        return -1.0
    return math.log(strength / thr) / alpha_h / 24.0


def project(strength, alpha_h, days):
    return strength * math.exp(-alpha_h * days * 24.0)


def fact_text(it):
    parts = [str(it.get("subject") or ""), str(it.get("predicate") or ""), str(it.get("obj") or "")]
    return " ".join([p for p in parts if p]).strip()


def dedupe_key(text):
    return "".join(text.split())[:14]


def load(path):
    if not path.exists():
        raise SystemExit("找不到文件：%s" % path)
    rows = json.loads(path.read_text(encoding="utf-8"))
    return rows if isinstance(rows, list) else list(rows.values())


def candidates(base, now, skip_sources):
    facts = [i for i in load(base / "fact.json") if not i.get("invalidated")]
    events = [i for i in load(base / "event_snapshot.json")
              if i.get("status") == "committed" and not i.get("invalidated") and not i.get("degraded")]

    skipped = 0
    out = []
    for it in facts:
        src = str(it.get("source_doc_id") or "")
        if src in skip_sources:
            skipped += 1
            continue
        s = stability_fact(it)
        a = alpha_fact(it, s)
        w = as_float(it.get("weight"))
        d = days_left(w, MIN_FACT_SCORE, a)
        lr = as_int(it.get("last_recall_ts"))
        quiet = 10 ** 6 if lr == 0 else (now - lr) // 86400
        out.append({
            "kind": "fact", "id": it.get("fact_id"), "strength": w, "thr": MIN_FACT_SCORE,
            "alpha": a, "days": d, "imp": as_float(it.get("imp")),
            "recalls": as_int(it.get("recalls")), "quiet": quiet, "lr": lr,
            "src": src, "text": fact_text(it),
        })
    for it in events:
        s = stability_event(it)
        a = alpha_event(it, s)
        w = as_float(it.get("a"))
        d = days_left(w, MIN_EVENT_SCORE, a)
        lr = as_int(it.get("last_recall_ts"))
        quiet = 10 ** 6 if lr == 0 else (now - lr) // 86400
        out.append({
            "kind": "ev", "id": it.get("node_id"), "strength": w, "thr": MIN_EVENT_SCORE,
            "alpha": a, "days": d, "imp": as_float(it.get("imp")),
            "recalls": as_int(it.get("recalls")), "quiet": quiet, "lr": lr,
            "src": str(it.get("doc_id") or ""), "text": it.get("summary") or it.get("content") or "",
        })
    return out, len(facts), len(events), skipped


def norm_text(text):
    """去重口径：只留汉字/数字/字母，避免标点与空格差异漏掉重复。"""
    return "".join(ch for ch in str(text) if ch.isalnum())


def dedupe_text(rows):
    """规则 B：同一段文本只留一条 —— 权重最高者，其次 last_recall_ts 最新者。"""
    best = {}
    for r in rows:
        k = norm_text(r["text"])[:40]
        if not k:
            continue
        cur = best.get(k)
        if cur is None:
            best[k] = r
            continue
        if (r["strength"], r["lr"]) > (cur["strength"], cur["lr"]):
            best[k] = r
    kept = list(best.values())
    kept += [r for r in rows if not norm_text(r["text"])]
    return kept, len(rows) - len(kept)


def pick(rows, top):
    ok = []
    for r in rows:
        if r["imp"] < IMP_MIN:
            continue
        if r["days"] < DAYS_MIN or r["days"] >= DAYS_MAX:
            continue
        if r["quiet"] < QUIET_DAYS:
            continue
        ok.append(r)

    ok.sort(key=lambda r: (-r["imp"], r["days"]))
    return len(ok), ok[:top]


def main():
    ap = argparse.ArgumentParser()
    here = Path(__file__).resolve()
    # tools/ -> 插件根 -> plugins -> data -> 仓库根（本仓库是 data/plugins/<插件>/tools/）
    repo = here.parents[4]
    default_base = repo / "data" / "plugin_data" / "astrbot_plugin_qq_toolbox" / "memory_v2"
    if not default_base.exists():
        default_base = here.parents[4] / "plugin_data" / "astrbot_plugin_qq_toolbox" / "memory_v2"
    ap.add_argument("--base", default=str(default_base))
    ap.add_argument("--top", type=int, default=3)
    ap.add_argument("--include-v1", action="store_true",
                    help="把 v1memory 迁移条目也放进候选（默认排除：未人工验过语义）")
    args = ap.parse_args()
    base = Path(args.base)
    now = int(time.time())

    skip_sources = set() if args.include_v1 else {"v1memory"}
    rows, n_fact, n_ev, skipped = candidates(base, now, skip_sources)
    print("源：%s" % base)
    print("存活：事实 %d 条、可用事件 %d 条（已排除 invalidated / pending / degraded）" % (n_fact, n_ev))
    print("规则 A：跳过 v1memory 迁移条目 %d 条；留下 %d 条参与计算" % (skipped, len(rows)))
    rows_raw = rows
    rows, dup = dedupe_text(rows_raw)
    print("规则 B：同文本去重再减 %d 条" % dup)
    print("按 strength 算的 days_left 分布：")
    for lo, hi in ((0, 1), (1, 3), (3, 7), (7, 15), (15, 30), (30, 10 ** 6)):
        b = [r for r in rows if lo <= r["days"] < hi]
        hb = [r for r in b if r["imp"] >= IMP_MIN]
        tag = ">=30" if hi == 10 ** 6 else "%d-%d" % (lo, hi)
        print("   %8s 天：%4d 条（imp>=%.1f 的 %3d 条）" % (tag, len(b), IMP_MIN, len(hb)))

    total_ok, chosen = pick(rows, max(1, args.top))
    print("")
    print("合格候选 %d 条，今晚挑 %d 条：" % (total_ok, len(chosen)))
    for idx, r in enumerate(chosen, 1):
        # 复习 = boost(+0.08) 且 recalls+1 → S 变大 → alpha 变小。
        # S=(1+2imp)(1+1.5n)，imp 那一项约掉，只剩 n 的比值：
        n_old = max(0, r["recalls"])
        n_new = min(STAB_RECALL_MAX, n_old + 1)
        if n_new == n_old:
            shrink = 1.0
        else:
            shrink = (1.0 + STAB_RECALL_BETA * n_old) / (1.0 + STAB_RECALL_BETA * n_new)
        new_strength = min(1.0, r["strength"] + BOOST_DELTA)
        new_alpha = r["alpha"] * shrink
        new_days = days_left(new_strength, r["thr"], new_alpha)
        print("")
        print("[%d] %s  imp=%.1f  recalls=%d  上次被想起=%s" % (
            idx, "事实" if r["kind"] == "fact" else "情景", r["imp"], r["recalls"],
            "从没有过" if r["quiet"] >= 10 ** 6 else "%d 天前" % r["quiet"]))
        print("    %s" % r["text"][:110])
        print("    强度 %.3f（门槛 %.2f），现在还能撑 %.1f 天；不复习 7 天后剩 %.3f" % (
            r["strength"], r["thr"], r["days"], project(r["strength"], r["alpha"], 7)))
        print("    复习后：强度 %.3f、S 放大 %.2fx，还能撑 %.1f 天；30 天后剩 %.3f" % (
            new_strength, (1.0 / shrink if shrink else 1.0), new_days,
            project(new_strength, new_alpha, 30)))
        print("    id=%s" % r["id"])
    if not chosen:
        print("今晚没有合格候选（可能都还太结实，或已低于门槛捞不回来了）。")


if __name__ == "__main__":
    main()

