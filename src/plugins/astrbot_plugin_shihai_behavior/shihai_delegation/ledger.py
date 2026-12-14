"""账本与配额：每一次委派都留一条，每一天的画图张数都有上限。"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path


from .workorder import state_dir


def _state_dir() -> Path:
    # 2026-12-11：路径统一由 workorder 推导（仓库内 data/delegation/state），
    # 原来写死 C:/shihai/state，本机没有这个目录。
    return state_dir()


def emit(kind: str, payload: dict) -> dict:
    """统一记账入口。append-only，一天一个文件，写坏了不影响主流程。"""
    d = _state_dir()
    d.mkdir(parents=True, exist_ok=True)
    rec = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "kind": kind, **payload}
    line = json.dumps(rec, ensure_ascii=False)
    with open(d / f"delegation-{time.strftime('%Y%m%d')}.jsonl", "a", encoding="utf-8") as f:
        f.write(line + "\n")
    return rec


def _quota_path() -> Path:
    d = _state_dir()
    d.mkdir(parents=True, exist_ok=True)
    return d / "quota.json"


def _load_quota() -> dict:
    p = _quota_path()
    if not p.exists():
        return {}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return {}


def quota_left(kind: str) -> int:
    """kind: image / text / file / audio。上限来自环境变量，默认生图 3 张/天。"""
    default = {"image": 3, "text": 200, "file": 200, "audio": 5}.get(kind, 200)
    cap = int(os.environ.get(f"SHIHAI_QUOTA_{kind.upper()}", default))
    used = _load_quota().get(f"{time.strftime('%Y%m%d')}:{kind}", 0)
    return max(0, cap - used)


def take_quota(kind: str) -> None:
    q = _load_quota()
    key = f"{time.strftime('%Y%m%d')}:{kind}"
    q[key] = q.get(key, 0) + 1
    _quota_path().write_text(json.dumps(q, ensure_ascii=False), encoding="utf-8")
