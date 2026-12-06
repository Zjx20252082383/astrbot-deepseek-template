# -*- coding: utf-8 -*-
"""当晚日记漏写后的有限补跑。

原 AstrBot 定时任务仍负责 23:30 写日记。23:35 后若当天文件仍没有正文，
本脚本通过 AstrBot 现有 cron API 建一个一次性补跑任务；同一天最多两次，
相邻两次至少间隔 20 分钟。不会补造之前停机日期的日记，也不会打印会话标识。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

BASE = Path(__file__).resolve().parents[2]
CONFIG_FILE = BASE / "data" / "cmd_config.json"
DIARY_DIR = BASE / "data" / "plugin_data" / "astrbot_plugin_dafeiyu" / "diary"
STATE_FILE = BASE / "ops" / "watchdog" / "diary_catchup_state.json"
LOG_FILE = BASE / "data" / "watchdog.log"
CATCHUP_HOUR = 23
CATCHUP_MINUTE = 35
MAX_ATTEMPTS = 2
RETRY_INTERVAL_SECONDS = 20 * 60
RUN_DELAY_SECONDS = 75


def log(message: str) -> None:
    line = f"{datetime.now():%m-%d %H:%M:%S} [diary-catchup] {message}"
    try:
        LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
        with LOG_FILE.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except OSError:
        pass


def load_state(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError, TypeError):
        return {}


def save_state(path: Path, state: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def diary_has_entry(path: Path) -> bool:
    try:
        return bool(path.read_text(encoding="utf-8-sig").strip())
    except OSError:
        return False


def should_catch_up(now: datetime, diary_dir: Path, state: dict) -> tuple[bool, str]:
    if (now.hour, now.minute) < (CATCHUP_HOUR, CATCHUP_MINUTE):
        return False, "not_due"
    day = now.date().isoformat()
    if diary_has_entry(diary_dir / f"{day}.md"):
        return False, "written"
    if state.get("date") == day:
        if int(state.get("attempts") or 0) >= MAX_ATTEMPTS:
            return False, "attempt_limit"
        elapsed = now.timestamp() - float(state.get("last_created_ts") or 0)
        if elapsed < RETRY_INTERVAL_SECONDS:
            return False, "retry_cooldown"
    return True, "missing"


def request_json(base_url: str, path: str, *, token: str = "", body: dict | None = None) -> dict:
    data = None if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(base_url + path, data=data,
                                 method="GET" if body is None else "POST")
    req.add_header("Accept", "application/json")
    if data is not None:
        req.add_header("Content-Type", "application/json; charset=utf-8")
    if token:
        req.add_header("Authorization", "Bearer " + token)
    with urllib.request.urlopen(req, timeout=8) as resp:
        return json.load(resp)


def find_diary_job(jobs: list) -> dict | None:
    for job in jobs:
        if not isinstance(job, dict) or not job.get("enabled") or job.get("run_once"):
            continue
        text = " ".join(str(job.get(k) or "") for k in ("name", "description", "note"))
        if job.get("job_type") == "active_agent" and job.get("cron_expression") and (
                "write_diary" in text or "写日记" in text):
            return job
    return None


def build_catchup_payload(job: dict, now: datetime) -> dict:
    old_payload = job.get("payload") or {}
    session = old_payload.get("session")
    if not session:
        raise ValueError("原日记任务缺少会话，未创建补跑")
    day = now.date().isoformat()
    note = (
        f"今晚的定时日记可能没有成功落盘。请先用 read_diary 查看最近一篇；"
        f"如果已经存在 {day} 的日记，不要重复写，也不要发消息。"
        f"只有今天仍没有日记时，才调用 write_diary，写今天真实发生过的事和此刻的心情。"
        "只能依据已有对话与记忆，不得编造；完成后不要发送任何聊天消息。"
    )
    body = {
        "name": f"日记漏写补跑-{day}",
        "session": session,
        "note": note,
        "description": note,
        "run_once": True,
        "run_at": (now + timedelta(seconds=RUN_DELAY_SECONDS)).isoformat(timespec="seconds"),
        "timezone": "Asia/Shanghai",
        "enabled": True,
    }
    for key in ("persona_id", "provider_id"):
        if old_payload.get(key):
            body[key] = old_payload[key]
    return body


def run() -> int:
    now = datetime.now()
    state = load_state(STATE_FILE)
    needed, reason = should_catch_up(now, DIARY_DIR, state)
    if not needed:
        return 0

    cfg = json.loads(CONFIG_FILE.read_text(encoding="utf-8-sig"))
    dashboard = cfg.get("dashboard") or {}
    base_url = f"http://127.0.0.1:{int(dashboard.get('port', 6185))}"
    login = request_json(base_url, "/api/auth/login", body={
        "username": dashboard.get("username", ""),
        "password": dashboard.get("password", ""),
    })
    token = str((login.get("data") or {}).get("token") or "")
    if not token:
        raise RuntimeError("AstrBot 登录未返回令牌")
    listed = request_json(base_url, "/api/cron/jobs", token=token)
    job = find_diary_job(listed.get("data") or [])
    if not job:
        raise RuntimeError("没有找到启用的日记定时任务")
    created = request_json(base_url, "/api/cron/jobs", token=token,
                           body=build_catchup_payload(job, now))
    if created.get("status") != "ok":
        raise RuntimeError("补跑任务创建失败")

    day = now.date().isoformat()
    previous = state if state.get("date") == day else {}
    save_state(STATE_FILE, {
        "date": day,
        "attempts": int(previous.get("attempts") or 0) + 1,
        "last_created_ts": now.timestamp(),
    })
    log("当天日记未落盘，已创建一次性补跑；不写消息、不补造历史日期")
    return 0


def self_test() -> int:
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        before = datetime(2026, 12, 6, 23, 34)
        after = datetime(2026, 12, 6, 23, 36)
        assert should_catch_up(before, root, {}) == (False, "not_due")
        assert should_catch_up(after, root, {}) == (True, "missing")
        (root / "2026-12-06.md").write_text("## 23:30\n真实日记", encoding="utf-8")
        assert should_catch_up(after, root, {}) == (False, "written")
        (root / "2026-12-06.md").unlink()
        recent = {"date": "2026-12-06", "attempts": 1,
                  "last_created_ts": after.timestamp()}
        assert should_catch_up(after, root, recent) == (False, "retry_cooldown")
        limited = {"date": "2026-12-06", "attempts": 2,
                   "last_created_ts": after.timestamp() - RETRY_INTERVAL_SECONDS - 1}
        assert should_catch_up(after, root, limited) == (False, "attempt_limit")
        job = {"payload": {"session": "local:test", "sender_id": "do-not-copy"}}
        payload = build_catchup_payload(job, after)
        assert payload["run_once"] is True and payload["session"] == "local:test"
        assert "sender_id" not in payload and "read_diary" in payload["note"]
    print("diary_catchup self-test: 7 assertions passed")
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args()
    if args.self_test:
        raise SystemExit(self_test())
    try:
        raise SystemExit(run())
    except Exception as exc:  # 守护脚本不能因一次补跑失败而退出整个 watchdog
        log(f"补跑未创建：{type(exc).__name__}: {exc}")
        raise SystemExit(0)
