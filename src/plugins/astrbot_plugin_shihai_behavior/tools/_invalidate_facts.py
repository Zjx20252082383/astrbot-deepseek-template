# -*- coding: utf-8 -*-
"""定点纠错回写：把指定 fact_id 标成 invalidated（只降权、留痕、不删）。

默认 dry-run，只打印要改什么；加 --apply 才写盘，写前先备份 fact.json。

用法：
    python tools/_invalidate_facts.py                       # 看会改哪两条
    python tools/_invalidate_facts.py --ids fact:aaa,fact:bbb --reason "..." --apply
    python tools/_invalidate_facts.py --base <dir> --apply  # 对副本演练

注意：AstrBot 活着的时候 FactBank.tick() 每 ≥5 分钟整库 save 一次，
会把外部对 fact.json 的写入覆盖掉。所以 --apply 必须在机器人停着的时候跑
（跟重启攒成同一批），或者只对副本跑做演练。
"""
from __future__ import annotations

import argparse
import json
import os
import time
from pathlib import Path

DEFAULT_IDS = ["fact:8859d8e8380fa340", "fact:7287212a50291598"]
DEFAULT_REASON = "实际是他说『你是我创造出来的』，v1 迁移时主语被篡改，非她的自我认知。"


def main():
    ap = argparse.ArgumentParser()
    here = Path(__file__).resolve()
    repo = here.parents[4]
    default_base = repo / "data" / "plugin_data" / "astrbot_plugin_qq_toolbox" / "memory_v2"
    ap.add_argument("--base", default=str(default_base))
    ap.add_argument("--ids", default=",".join(DEFAULT_IDS))
    ap.add_argument("--reason", default=DEFAULT_REASON)
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args()

    base = Path(args.base)
    path = base / "fact.json"
    if not path.exists():
        raise SystemExit("找不到 fact.json：%s" % path)
    rows = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(rows, list):
        rows = list(rows.values())

    ids = [s.strip() for s in args.ids.split(",") if s.strip()]
    hit = 0
    for it in rows:
        if it.get("fact_id") not in ids:
            continue
        hit += 1
        print("[%s] 现在 invalidated=%s weight=%.3f" % (
            it.get("fact_id"), it.get("invalidated"), float(it.get("weight") or 0)))
        print("     %s" % (str(it.get("subject") or "") + str(it.get("obj") or ""))[:100])
        if args.apply:
            it["invalidated"] = True
            it["weight"] = 0.05
            it["invalidated_reason"] = args.reason
            it["invalidated_ts"] = int(time.time())
            print("     -> 已改：invalidated=True, weight=0.05")

    missing = [i for i in ids if not any(r.get("fact_id") == i for r in rows)]
    if missing:
        print("找不到这些 id：%s" % ", ".join(missing))
    print("命中 %d 条 / 目标 %d 条" % (hit, len(ids)))

    if not args.apply:
        print("dry-run：未写盘。加 --apply 才落盘（务必先停 AstrBot）。")
        return

    stamp = time.strftime("%Y%m%d-%H%M%S")
    backup = base / ("fact.json.bak.%s" % stamp)
    backup.write_bytes(path.read_bytes())
    tmp = base / "fact.json.tmp"
    tmp.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(str(tmp), str(path))
    alive = sum(1 for r in rows if not r.get("invalidated"))
    print("已写盘。备份：%s" % backup.name)
    print("总条目 %d，其中仍存活 %d" % (len(rows), alive))


if __name__ == "__main__":
    main()
