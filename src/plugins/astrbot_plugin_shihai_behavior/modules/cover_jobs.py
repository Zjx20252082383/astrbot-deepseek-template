"""翻唱作业台账：记录每一次翻唱从开唱到发出去的状态。

为什么要落盘：翻唱是进程级后台任务，做完才发现失败等于石沉大海。
一份能读的台账让"她说过要唱、到底唱没唱"在重启之后仍然查得到，
也让重复的歌不会同时跑两遍。
"""

from __future__ import annotations

import json
import os
import time
import uuid
from pathlib import Path

from astrbot.api import logger
from astrbot.core.utils.astrbot_path import get_astrbot_plugin_data_path

FILE_NAME = "cover_jobs.json"
ACTIVE_STATES = ("searching", "rendering", "sending")
KEEP_SECONDS = 24 * 3600
MAX_JOBS = 40


def _path() -> Path:
    directory = Path(get_astrbot_plugin_data_path()) / "shihai"
    directory.mkdir(parents=True, exist_ok=True)
    return directory / FILE_NAME


def load() -> dict:
    path = _path()
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as error:  # noqa: BLE001 - 台账坏了不能挡住翻唱
        logger.warning(f"[ai_cover] 作业台账读取失败: {type(error).__name__} {error}")
        return {}
    return data if isinstance(data, dict) else {}


def _save(jobs: dict) -> None:
    path = _path()
    try:
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(jobs, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, path)
    except Exception as error:  # noqa: BLE001
        logger.warning(f"[ai_cover] 作业台账写入失败: {type(error).__name__} {error}")


def create(kind: str, title: str, model: str, target: str,
           audio: str = "", query: str = "") -> dict:
    jobs = load()
    now = time.time()
    jobs = {k: v for k, v in jobs.items()
            if not (v.get("state") not in ACTIVE_STATES
                    and now - float(v.get("updated_at", 0)) > KEEP_SECONDS)}
    if len(jobs) >= MAX_JOBS:
        oldest = sorted(jobs.items(), key=lambda kv: kv[1].get("updated_at", 0))
        for key, _ in oldest[: len(jobs) - MAX_JOBS + 1]:
            jobs.pop(key, None)
    job_id = uuid.uuid4().hex[:12]
    jobs[job_id] = {
        "id": job_id,
        "kind": kind,
        "title": title,
        "model": model,
        "target": target,
        "audio": audio,
        "query": query,
        "state": "queued",
        "note": "",
        "created_at": now,
        "updated_at": now,
    }
    _save(jobs)
    return jobs[job_id]


def update(job_id: str, state: str = "", note: str = "") -> None:
    jobs = load()
    job = jobs.get(job_id)
    if not job:
        return
    if state:
        job["state"] = state
    if note:
        job["note"] = note
    job["updated_at"] = time.time()
    _save(jobs)


def running_titles() -> list[str]:
    """还在跑的作业标题，用来挡住同一首歌同时翻两遍。
"""
    jobs = load()
    return [str(j.get("title") or "") for j in jobs.values()
            if j.get("state") in ACTIVE_STATES]


def mark_interrupted() -> int:
    """进程重启后，上一轮没跑完的作业按中断处理，不留假的"进行中"。
"""
    jobs = load()
    now = time.time()
    hit = 0
    for job in jobs.values():
        if job.get("state") in ACTIVE_STATES or job.get("state") == "queued":
            job["state"] = "interrupted"
            job["note"] = "进程重启，本轮未做完"
            job["updated_at"] = now
            hit += 1
    if hit:
        _save(jobs)
    return hit
