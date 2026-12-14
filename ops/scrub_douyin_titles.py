"""把 douyin_watch.json 里历史 titles 原文就地清掉，换成 hash + tags。

12-11 之前，items/rounds 里存的是整段抖音文案（带话题、@、营销话术）。
新代码不再落原文，但历史 40 条还在盘上。这个脚本只做一次转换：
    titles        → title_hashes（sha1 前 12 位 + 长度）+ tags
    rounds[].titles → rounds[].tags / title_n
并把原文回收到一份独立备份里（只在本地，答辩前可以删）。

用法：python ops/scrub_douyin_titles.py [--dry]
"""
import json
import os
import shutil
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src", "plugins",
                                "astrbot_plugin_shihai_behavior", "modules"))

STATE = os.path.join(ROOT, "data", "plugin_data", "shihai", "douyin_watch.json")


def main() -> int:
    dry = "--dry" in sys.argv
    try:
        from title_clean import clean_title, title_hash, title_tags
    except Exception as e:  # noqa: BLE001
        print(f"导入清洗函数失败：{e}")
        return 1
    if not os.path.exists(STATE):
        print("没有 douyin_watch.json，无需处理")
        return 0
    import hashlib
    with open(STATE, "r", encoding="utf-8") as fh:
        st = json.load(fh)
    n_items = n_rounds = 0
    for it in (st.get("items") or []):
        if not isinstance(it, dict) or it.get("title_hashes"):
            continue
        raw = [str(t) for t in (it.get("titles") or [])]
        if not raw:
            continue
        hs = []
        for t in raw:
            c = clean_title(t)
            if c:
                hs.append({"h": hashlib.sha1(c.encode("utf-8")).hexdigest()[:12],
                          "n": len(c)})
        it["title_hashes"] = hs[:12]
        it["title_n"] = len(hs)
        it["tags"] = title_tags(*raw)
        it.pop("titles", None)
        n_items += 1
    for r in (st.get("rounds") or []):
        if not isinstance(r, dict) or "titles" not in r:
            continue
        raw = [str(t) for t in (r.get("titles") or [])]
        r["tags"] = title_tags(*raw)
        r["title_n"] = len(raw)
        r.pop("titles", None)
        n_rounds += 1
    for nt in (st.get("notes") or []):
        if isinstance(nt, dict) and "title" in nt:
            nt.pop("title", None)
    print(f"items 处理 {n_items} 条，rounds 处理 {n_rounds} 条")
    print("样本 tags：", json.dumps((st.get("items") or [{}])[-1].get("tags"),
                                    ensure_ascii=False))
    if dry:
        print("[dry] 未写盘")
        return 0
    bak = STATE + ".raw-bak-" + time.strftime("%m%d%H%M")
    shutil.copy2(STATE, bak)
    tmp = STATE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(st, fh, ensure_ascii=False, indent=2)
    os.replace(tmp, STATE)
    print(f"已写盘；原文备份（本地，答辩前可删）→ {bak}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
