"""任务队列：把长活挂后台，聊天进程只负责“收单”和“查状态”。

SQLite 一张 jobs 表 + 守护线程。进程重启后，超心跳的 running 会被标为 interrupted，
可以按 attempt 上限重跑——不会出现“永远卡在跑”的单。
"""
from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
import traceback
from pathlib import Path

_LOCK = threading.Lock()
_LOCAL = threading.local()
WORKER_STARTED = False
MAX_ATTEMPT = 2
STALE_SECONDS = 1800  # 超过 30 分钟还 running 的，视为已死


from .workorder import state_dir


def _db_path() -> Path:
    d = state_dir()
    d.mkdir(parents=True, exist_ok=True)
    return d / "jobs.db"


def _conn() -> sqlite3.Connection:
    c = getattr(_LOCAL, "c", None)
    if c is None:
        c = sqlite3.connect(_db_path(), timeout=15, check_same_thread=False)
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("""CREATE TABLE IF NOT EXISTS jobs(
            id TEXT PRIMARY KEY, kind TEXT, payload TEXT,
            state TEXT, result TEXT, attempt INTEGER,
            created REAL, started REAL, finished REAL)""")
        c.commit()
        _LOCAL.c = c
    return c


def enqueue(kind: str, payload: dict) -> str:
    jid = time.strftime("%m%d%H%M") + "-" + os.urandom(3).hex()
    with _LOCK:
        c = _conn()
        c.execute("INSERT INTO jobs VALUES(?,?,?,?,?,?,?,?,?)",
                  (jid, kind, json.dumps(payload, ensure_ascii=False),
                   "pending", None, 0, time.time(), None, None))
        c.commit()
    return jid


def _claim() -> dict | None:
    with _LOCK:
        c = _conn()
        row = c.execute("SELECT id,kind,payload,attempt FROM jobs WHERE state='pending' "
                        "ORDER BY created LIMIT 1").fetchone()
        if not row:
            return None
        c.execute("UPDATE jobs SET state='running', started=?, attempt=attempt+1 WHERE id=?",
                  (time.time(), row[0]))
        c.commit()
        return {"id": row[0], "kind": row[1], "payload": json.loads(row[2]), "attempt": row[3] + 1}


def _finish(jid: str, state: str, result: dict | None) -> bool:
    """只有还处于 running 的单才允许被 worker 落结果。

    2026-12-14：加了 state='running' 这个 CAS。否则用户中途 cancel（state 已是
    cancelled），worker 跑完回来还是会把它刷成 done，等于"撤了又自己复活"。
    """
    with _LOCK:
        c = _conn()
        cur = c.execute("UPDATE jobs SET state=?, result=?, finished=? "
                        "WHERE id=? AND state='running'",
                        (state, json.dumps(result or {}, ensure_ascii=False), time.time(), jid))
        c.commit()
        return cur.rowcount > 0


# ---------------- 中途撤回 ----------------
# 三个全局状态：worker 线程当前在跑哪一单、每单的撤回事件、每单的子进程句柄。
# 单 worker 串行，所以线程局部变量取当前 jid 是安全的。
_CURRENT = threading.local()
_CANCEL: dict[str, threading.Event] = {}
_PROCS: dict[str, object] = {}


def current_jid() -> str:
    return getattr(_CURRENT, "jid", "") or ""


def register_proc(jid: str, proc) -> None:
    with _LOCK:
        _PROCS[jid] = proc


def unregister_proc(jid: str) -> None:
    with _LOCK:
        _PROCS.pop(jid, None)


def is_cancelled(jid: str = "") -> bool:
    j = jid or current_jid()
    if not j:
        return False
    with _LOCK:
        ev = _CANCEL.get(j)
    return bool(ev and ev.is_set())


def cancel(jid: str, reason: str = "用户撤回") -> dict:
    """撤回一单。排队中的直接作废；已开跑的会让 runner 立刻停手。

    Trae 那条路只能停掉"等待脚本"，它已经粘进 Trae 会话的指令撤不回来——
    这是 GUI 自动化的硬限制，不是这里偷懒，返回文案里如实说。
    """
    proc = None
    with _LOCK:
        c = _conn()
        row = c.execute("SELECT state FROM jobs WHERE id=?", (jid,)).fetchone()
        if not row:
            return {"ok": False, "reason": "没有这个任务编号"}
        st = row[0]
        if st not in ("pending", "running"):
            label = {"done": "已经做完了", "failed": "已经失败了",
                     "cancelled": "已经撤过了", "interrupted": "上次断在执行中"}.get(st, st)
            return {"ok": False, "reason": f"这一单{label}，撤不了"}
        c.execute("UPDATE jobs SET state='cancelled', result=?, finished=? WHERE id=?",
                  (json.dumps({"ok": False, "reason": reason}, ensure_ascii=False),
                   time.time(), jid))
        c.commit()
        ev = _CANCEL.get(jid)
        if ev is None:
            ev = threading.Event()
            _CANCEL[jid] = ev
        ev.set()
        proc = _PROCS.get(jid)
    if proc is not None:
        try:
            proc.terminate()
        except Exception:  # noqa: BLE001 - 进程可能已自行退出
            pass
    return {"ok": True, "was": st, "reason": reason}



def job(jid: str) -> dict:
    c = _conn()
    row = c.execute("SELECT id,kind,state,result,attempt,created,finished FROM jobs WHERE id=?",
                    (jid,)).fetchone()
    if not row:
        return {"ok": False, "reason": "没有这个任务"}
    return {"ok": True, "id": row[0], "kind": row[1], "state": row[2],
            "result": json.loads(row[3]) if row[3] else None,
            "attempt": row[4], "created": row[5], "finished": row[6]}


def progress(jid: str) -> dict:
    """给聊天层用的一句话。不阻塞：查一次就返回，没完成就如实说“还在做”。"""
    j = job(jid)
    if not j["ok"]:
        return j
    st, payload = j["state"], j["result"] or {}
    why = ""
    try:
        src = json.loads(_conn().execute("SELECT payload FROM jobs WHERE id=?", (jid,)).fetchone()[0])
        why = (src.get("goal") or src.get("why") or "")[:14]
    except Exception:
        pass
    elapsed = int((j["finished"] or time.time()) - j["created"])
    if st == "pending":
        n = _conn().execute("SELECT COUNT(*) FROM jobs WHERE state='pending' AND created<?",
                            (j["created"],)).fetchone()[0]
        line = f"还在排队{f'，前面还有 {n} 单' if n else ''}"
    elif st == "running":
        line = f"还在{('做「' + why + '」') if why else '执行'}，已经 {elapsed} 秒"
    elif st == "done":
        line = "好了"
    elif st == "failed":
        line = f"没成：{payload.get('reason') or '未通过验收'}"
    elif st == "cancelled":
        line = "撤了" + (f"：{payload['reason']}" if payload.get("reason") else "")
    else:
        line = "上次断在执行中，已标记，可重派"
    return {"ok": True, "state": st, "line": line, "elapsed": elapsed,
            "result": payload if st == "done" else None}


def stats() -> dict:
    c = _conn()
    rows = c.execute("SELECT state, COUNT(*) FROM jobs GROUP BY state").fetchall()
    return {s: n for s, n in rows}


def recover() -> dict:
    """进程重启时调用：把僵死的 running 标为 interrupted，可重跑的直接回队列。"""
    now, out = time.time(), {"interrupted": 0, "requeued": 0}
    with _LOCK:
        c = _conn()
        rows = c.execute("SELECT id,attempt FROM jobs WHERE state='running'").fetchall()
        for jid, attempt in rows:
            if attempt <= MAX_ATTEMPT:
                c.execute("UPDATE jobs SET state='pending', started=NULL WHERE id=?", (jid,))
                out["requeued"] += 1
            else:
                c.execute("UPDATE jobs SET state='interrupted', finished=? WHERE id=?", (now, jid))
                out["interrupted"] += 1
        c.commit()
    return out


def _run_one(j: dict) -> dict:
    from . import pipeline, service
    p = j["payload"]
    if j["kind"] == "dispatch":
        return service.dispatch(**p)
    if j["kind"] == "pipeline":
        return pipeline.run_pipeline(**p)
    return {"ok": False, "reason": f"未知任务类型：{j['kind']}"}


def _loop(interval: float = 2.0) -> None:
    while True:
        try:
            j = _claim()
            if not j:
                time.sleep(interval)
                continue
            _CURRENT.jid = j["id"]
            try:
                res = _run_one(j)
                _finish(j["id"], "done" if res.get("ok") else "failed", res)
            except Exception:
                _finish(j["id"], "failed", {"ok": False, "reason": traceback.format_exc()[-400:]})
            finally:
                _CURRENT.jid = ""
        except Exception:
            time.sleep(interval)


def start(workers: int = 1) -> dict:
    """起守护线程。worker 数建议 1：既省额度，也免得同时烧两张图。"""
    global WORKER_STARTED
    if WORKER_STARTED:
        return {"started": False, "reason": "已在运行"}
    rec = recover()
    for i in range(max(1, workers)):
        threading.Thread(target=_loop, name=f"delegation-worker-{i}", daemon=True).start()
    WORKER_STARTED = True
    return {"started": True, "workers": workers, **rec}
