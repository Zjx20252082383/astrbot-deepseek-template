"""一次性清理快递相关的假数据（必须在 AstrBot 停下来的窗口里跑）。

做三件事：
1. data/plugin_data/shihai/tasks.json —— 删掉联调造的假快递任务（发件人 1069xxxx 是测试短号，
    而且 place 字段被旧正则写成了整条短信原文）。
2. data/plugin_data/shihai_sms/sms_records.json —— 删掉同样来源的测试短信。
3. data/plugin_data/shihai/task_context.json —— station_close 置空：驿站几点关门不固定，
    写死 23:00 会排出"赶在 23:00 前"这种编出来的计划。

跑法：python ops/fix_express_data.py [--dry]
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TASKS = ROOT / "data" / "plugin_data" / "shihai" / "tasks.json"
SMS = ROOT / "data" / "plugin_data" / "shihai_sms" / "sms_records.json"
CTX = ROOT / "data" / "plugin_data" / "shihai" / "task_context.json"

TEST_SENDERS = ("10690003", "10690004")


def _load(path: Path):
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def _save(path: Path, data) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)


def main() -> int:
    dry = "--dry" in sys.argv

    data = _load(TASKS) or {"version": 1, "tasks": []}
    tasks = data.get("tasks") or []
    keep, dropped = [], []
    for t in tasks:
        src = (t.get("source") or {}) if isinstance(t.get("source"), dict) else {}
        frm = str(src.get("from") or "")
        if frm in TEST_SENDERS:
            dropped.append(t.get("id") or "?")
            continue
        keep.append(t)
    print(f"tasks: 共 {len(tasks)} 条，删测试 {len(dropped)} 条 {dropped}，留 {len(keep)} 条")
    if dropped and not dry:
        data["tasks"] = keep
        _save(TASKS, data)

    sms = _load(SMS)
    def _sender(r):
        return str(r.get("sender") or r.get("from") or "")

    if isinstance(sms, list):
        kept = [r for r in sms if _sender(r) not in TEST_SENDERS]
        print(f"sms_records: 共 {len(sms)} 条，删 {len(sms) - len(kept)} 条，留 {len(kept)} 条")
        if len(kept) != len(sms) and not dry:
            _save(SMS, kept)
    elif isinstance(sms, dict):
        recs = sms.get("records") or []
        kept = [r for r in recs if _sender(r) not in TEST_SENDERS]
        print(f"sms_records: 共 {len(recs)} 条，删 {len(recs) - len(kept)} 条，留 {len(kept)} 条")
        if len(kept) != len(recs) and not dry:
            sms["records"] = kept
            _save(SMS, sms)
    else:
        print("sms_records: 没有文件")

    ctx = _load(CTX)
    if isinstance(ctx, dict):
        old = ctx.get("station_close")
        if old:
            print(f"task_context: station_close {old!r} -> ''")
            if not dry:
                ctx["station_close"] = ""
                ctx["source"] = "user_configured"
                _save(CTX, ctx)
        else:
            print("task_context: station_close 已经是空")
    else:
        print("task_context: 没有文件")

    print("done" + ("（dry run，没写盘）" if dry else ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
