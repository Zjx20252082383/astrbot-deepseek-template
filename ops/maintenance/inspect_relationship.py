#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""关系边状态观测：看 relations.json 里每个人的广度/深度到底是多少。

    python scripts\\inspect_relationship.py [relations.json 的路径]

不给路径就在仓库里搜（默认会找 data/ 下的 relations.json）。
输出每个人一条：话题类别、类别数、breadth、private_n、depth、r、按 now 重算的近期广度。

用途：验证"广度失效"是否真的修好了。改之前八条普通消息广度就到 0.94，
改之后应该落在 0.2~0.6。若某人 breadth 仍是 0.95 以上而 categories 只有三类，
说明状态文件是旧格式且没被迁移，或者还在跑旧代码。
"""
from __future__ import annotations

import importlib.util
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
REL = ROOT / "plugins" / "astrbot_plugin_shihai" / "mind" / "relationship.py"

_spec = importlib.util.spec_from_file_location("shihai_relationship", REL)
relm = importlib.util.module_from_spec(_spec)
sys.modules["shihai_relationship"] = relm
_spec.loader.exec_module(relm)


def find_state() -> Path | None:
    if len(sys.argv) > 1:
        p = Path(sys.argv[1])
        return p if p.exists() else None
    for p in sorted(ROOT.rglob("relations.json")):
        if "_backup" in str(p) or "backups" in str(p):
            continue
        return p
    return None


def main() -> int:
    p = find_state()
    if p is None:
        print("没找到 relations.json。关系层还没在生产里跑过，或者路径不对。")
        print("可以直接把路径作为第一个参数传进来。")
        return 1
    print("状态文件：%s（%d 字节）" % (p, p.stat().st_size))
    raw = json.loads(p.read_text(encoding="utf-8"))
    edges = raw.get("edges") or []
    if not edges:
        print("文件里没有边。")
        return 0
    now = time.time()
    print()
    print("%-12s %-6s %-28s %-8s %-6s %-7s %-7s %-7s"
          % ("person", "类数", "话题类别", "breadth", "自述", "depth", "r", "近期B"))
    print("-" * 100)
    for d in edges:
        e = relm.RelationEdge.from_dict(d)
        recent = e.breadth(now)
        print("%-12s %-6d %-28s %-8.3f %-6d %-7.3f %-7.3f %-7.3f"
              % (e.person[:12], len(e.topics),
                 ",".join(sorted(e.topics))[:28],
                 e.breadth(), e.private_n, e.depth(), e.r, recent))
    print()
    print("breadth = 1-exp(-类数/%.1f)，depth = 1-exp(-自述数/%.1f)"
          % (relm.BREADTH_SAT, relm.DEPTH_SAT))
    print("近期B 是按当前时刻、7 天半衰期重算的广度；breadth 列是历史累计口径。")
    print("判读：breadth 长期贴着 1.0 说明广度这一维还是失效的。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
