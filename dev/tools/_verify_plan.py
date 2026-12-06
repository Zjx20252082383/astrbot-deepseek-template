"""项目计划书事实核验脚本（只读）：统计运行时数据与代码量，输出可引用的数字。"""
import json
import os
import shutil
import sqlite3
import tempfile
from collections import Counter
from pathlib import Path

ROOT = Path(r"E:\Users\zjx\Desktop\deepseek接QQ小号")
MV2 = ROOT / "data" / "plugin_data" / "astrbot_plugin_qq_toolbox" / "memory_v2"


def load(name):
    p = MV2 / name
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else []


def main():
    graph = json.loads((ROOT / "data/plugin_data/shihai/shihai_graph.json").read_text(encoding="utf-8"))
    nodes = [v for v in graph.get("nodes", {}).values() if isinstance(v, dict)]
    print("graph_nodes", len(nodes), dict(Counter(v.get("type") for v in nodes)))
    print("graph_edges", len(graph.get("edges", {}) or {}))
    print("graph_sender_empty", sum(1 for v in nodes if not str(v.get("sender") or "").strip()))

    facts = load("fact.json")
    print("facts", len(facts), "has_sender_field", any("sender" in x for x in facts))
    print("facts_imp020", sum(1 for x in facts if abs(float(x.get("imp", 0) or 0) - 0.20) < 1e-6))
    print("facts_subject_uniq", len({str(x.get("subject") or "") for x in facts}))
    print("facts_predicate_uniq", len({str(x.get("predicate") or "") for x in facts}))
    events = load("event_snapshot.json")
    print("events", len(events), "events_imp020",
          sum(1 for x in events if abs(float(x.get("imp", 0) or 0) - 0.20) < 1e-6))
    print("events_low_a_0.05", sum(1 for x in events if float(x.get("a", 0) or 0) < 0.05))

    src = MV2 / "transcript.db"
    tmp = Path(tempfile.mkdtemp())
    for ext in ("", "-wal", "-shm"):
        p = Path(str(src) + ext)
        if p.exists():
            shutil.copy(str(p), str(tmp / ("t.db" + ext)))
    con = sqlite3.connect(str(tmp / "t.db"))
    tables = [r[0] for r in con.execute("select name from sqlite_master where type='table'")]
    print("tables", tables)
    for t in ("transcript", "transcript_fts"):
        if t in tables:
            print(t, con.execute(f"select count(*) from {t}").fetchone()[0])

    py = [p for p in (ROOT / "plugins").rglob("*.py") if "_backup_" not in str(p)]
    loc = sum(len(p.read_text(encoding="utf-8", errors="ignore").splitlines()) for p in py)
    print("plugin_py", len(py), "loc", loc)
    mods = len(list((ROOT / "plugins/astrbot_plugin_shihai_behavior/modules").glob("*.py")))
    mind = len(list((ROOT / "plugins/astrbot_plugin_shihai/mind").glob("*.py")))
    print("behavior_modules", mods, "mind_files", mind)


if __name__ == "__main__":
    main()
