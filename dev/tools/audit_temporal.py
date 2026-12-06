# -*- coding: utf-8 -*-
"""时间语义体检：把四套"未来/记忆"系统的硬伤一次性扫出来（只读）。

为什么要有这个脚本：
    「未来管理」视图背后其实是四套互不相知的库——AstrBot 的 cron_jobs、
    识海的 tasks.json、commitments.json、memory_v2 的 event_snapshot。
    每套都有自己的时间表示法与状态机，谁也不知道别人记了什么，于是同一个
    毛病可以在四个地方各犯一次（11-27 的 #8 cron 过期不终止、体测 13:20
    记错、"明天考高数"重复念，都是这么来的）。

    重构之前先把账摊开：这个脚本只读、不改任何文件，输出每一条违规的
    位置与原文，作为 docs/TEMPORAL_ARCH.md 的证据表。

用法：
    python tools/audit_temporal.py              # 人读的报告
    python tools/audit_temporal.py --json out.json
"""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
import time
from datetime import datetime, timezone, timedelta
from pathlib import Path

ROOT = Path(r"E:\Users\zjx\Desktop\deepseek接QQ小号")
DATA = ROOT / "data"
MEM = DATA / "plugin_data" / "astrbot_plugin_qq_toolbox" / "memory_v2"
SHI = DATA / "plugin_data" / "shihai"
CORE_DB = DATA / "data_v4.db"

CST = timezone(timedelta(hours=8))

# 「相对时间词」：出现即代表这条文本一旦离开写入那一刻就会失效。
REL_RX = re.compile(
    r"(今天|今日|今晚|今早|明天|明日|明早|明晚|后天|大后天|昨天|昨晚|前天|"
    r"刚才|刚刚|上周|下周|本周|这周|这会儿|待会|晚点|回头|今年|明年)")
WEEKDAY_RX = re.compile(r"周[一二三四五六日天]|礼拜[一二三四五六日天]")

VIOL: list[dict] = []


def w(code: str, where: str, detail: str, severity: str = "P1") -> None:
    VIOL.append({"code": code, "where": where, "detail": detail,
                 "severity": severity})


def load_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def fmt(ts: float) -> str:
    try:
        return datetime.fromtimestamp(float(ts), CST).strftime("%Y-%m-%d %H:%M")
    except (TypeError, ValueError, OSError):
        return "-"


# --------------------------------------------------------------------------
# A1 / A2：AstrBot cron_jobs —— 排期是否还落在未来
# --------------------------------------------------------------------------
def audit_cron(now_utc: datetime) -> None:
    if not CORE_DB.exists():
        w("A1-0", str(CORE_DB), "库不存在，跳过 cron 体检", "P2")
        return
    con = sqlite3.connect("file:%s?mode=ro" % CORE_DB.as_posix(), uri=True)
    con.row_factory = sqlite3.Row
    try:
        rows = con.execute("SELECT * FROM cron_jobs").fetchall()
    except sqlite3.DatabaseError as e:
        w("A1-1", "cron_jobs", "读表失败：%s" % e, "P2")
        return
    finally:
        con.close()

    for r in rows:
        jid, name = r["id"], str(r["name"] or "")
        status = str(r["status"] or "")
        run_once = int(r["run_once"] or 0)
        enabled = int(r["enabled"] or 0)
        nxt = str(r["next_run_time"] or "")
        payload = {}
        try:
            payload = json.loads(str(r["payload"] or "{}") or "{}")
        except ValueError:
            pass
        run_at = str(payload.get("run_at") or "")

        # 一次性任务却排到了过去：永远不会触发，状态还挂在 scheduled
        past_run_at = False
        if run_once and run_at:
            try:
                dt = datetime.fromisoformat(run_at.replace("Z", "+00:00"))
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=CST)
                if dt < now_utc:
                    past_run_at = True
            except ValueError:
                pass
        # 调度器视图里的 next_run_time 也在过去
        past_next = False
        if nxt:
            for f in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
                try:
                    dt = datetime.strptime(nxt, f).replace(tzinfo=timezone.utc)
                    past_next = dt < now_utc
                    break
                except ValueError:
                    continue

        if enabled and run_once and (past_run_at or past_next):
            w("A1-过期未终止", f"cron#{jid} {name}",
              "run_once=1 但排期在 %s（run_at=%s），status=%s——永不触发也不会自清" %
              (nxt or "-", run_at or "-", status), "P0")
        elif enabled and past_next and not run_once:
            w("A1-循环任务排到过去", f"cron#{jid} {name}",
              "next_run_time=%s 早于现在，status=%s" % (nxt, status), "P1")
        if run_once and status in ("scheduled", "pending") and past_run_at:
            w("A1-状态机缺口", f"cron#{jid} {name}",
              "过期的一次性任务没有落到 expired/failed 终态", "P1")


# --------------------------------------------------------------------------
# A2：承诺账簿 —— 挂着 open 却早已过期 / 相对原文泄漏
# --------------------------------------------------------------------------
def audit_commitments(now: float) -> None:
    raw = load_json(MEM / "commitments.json")
    if not isinstance(raw, list):
        w("A2-0", "commitments.json", "读不到或不是列表", "P2")
        return
    for it in raw:
        cid = str(it.get("cid") or "")
        text = str(it.get("text") or "")
        due = float(it.get("due_ts") or 0)
        due_text = str(it.get("due_text") or "")
        status = str(it.get("status") or "")
        repeat = str(it.get("repeat") or "")
        if status == "open" and due and due < now - 86400 and not repeat:
            w("A2-僵尸账", f"{cid} {text[:24]}",
              "open 但 due=%s（已过 %d 天），没有任何路径会关它" %
              (fmt(due), int((now - due) // 86400)), "P0")
        if due_text and (REL_RX.search(due_text) or WEEKDAY_RX.search(due_text)):
            w("A2-相对原文入库", f"{cid} {text[:24]}",
              "due_text=%r 是相对说法；显示端靠词表猜是否重算，词表外的会原样念出" %
              due_text[:24], "P1")
        if due and not due_text:
            w("A2-有戳无原文", f"{cid} {text[:24]}", "due_ts 有值但缺 due_text", "P2")


# --------------------------------------------------------------------------
# A3：行为任务（tasks.json）—— 状态机是否有过期不归档
# --------------------------------------------------------------------------
def audit_tasks(now: float) -> None:
    raw = load_json(SHI / "tasks.json")
    if isinstance(raw, dict):
        raw = raw.get("tasks")
    if not isinstance(raw, list):
        w("A3-0", "tasks.json", "读不到或结构不对（期望 list 或 {tasks:[...]}）", "P2")
        return
    live = {"planned", "reminded", "deferred", "pending"}
    for t in raw:
        tid = str(t.get("id") or "")
        title = str(t.get("title") or "")
        status = str(t.get("status") or "")
        if status not in live:
            continue
        end = float(t.get("window_end") or 0)
        remind = float(t.get("remind_at") or 0)
        due = max(end, remind)
        if due and due < now - 3600:
            w("A3-过期未归档", f"{tid} {title[:24]}",
              "status=%s 但窗口/提醒已过 %s" % (status, fmt(due)), "P1")


# --------------------------------------------------------------------------
# A4：memory_v2 事件 —— 事件时间缺失 / 相对原文进注入
# --------------------------------------------------------------------------
def audit_events(now: float) -> None:
    snap = load_json(MEM / "event_snapshot.json")
    if snap is None:
        w("A4-0", "event_snapshot.json", "读不到", "P2")
        return
    rows = snap if isinstance(snap, list) else list((snap or {}).values())
    n_rel, n_no_time, n_total = 0, 0, 0
    samples = []
    for ev in rows:
        if not isinstance(ev, dict):
            continue
        n_total += 1
        content = str(ev.get("content") or "")
        etime = int(ev.get("event_time") or 0)
        if REL_RX.search(content) or WEEKDAY_RX.search(content):
            n_rel += 1
            if len(samples) < 5:
                samples.append(content[:40])
            if not etime:
                n_no_time += 1
    if n_rel:
        w("A4-相对原文入记忆", "event_snapshot.json",
          "%d/%d 条事件原文含相对时间词，其中 %d 条 event_time=0（只能按话语时间算）"
          "｜样例：%s" % (n_rel, n_total, n_no_time, " / ".join(samples)), "P0")
    facts = load_json(MEM / "fact.json")
    if isinstance(facts, list):
        leak = [f for f in facts
                if isinstance(f, dict) and REL_RX.search(str(f.get("content") or ""))]
        if leak:
            w("A4-事实含相对时间", "fact.json",
              "%d/%d 条事实原文含相对时间词，注入时会被当成「正在发生」"
              "｜样例：%s" % (len(leak), len(facts),
                              str(leak[0].get("content"))[:40]), "P1")


# --------------------------------------------------------------------------
# A5：跨库互不知情 —— 同一天同一件事在多套库里各存一份
# --------------------------------------------------------------------------
def _keys(text: str) -> set:
    body = re.sub(r"[^\u4e00-\u9fa5A-Za-z0-9]+", " ", str(text))
    return {k for k in body.split() if len(k) >= 2}


def audit_cross(now: float) -> None:
    items = []
    raw = load_json(MEM / "commitments.json") or []
    for it in raw if isinstance(raw, list) else []:
        if str(it.get("status")) == "open":
            items.append(("commitment", str(it.get("text") or ""),
                          float(it.get("due_ts") or 0)))
    raw = load_json(SHI / "tasks.json") or []
    for t in raw if isinstance(raw, list) else []:
        if str(t.get("status")) in {"planned", "reminded", "deferred", "pending"}:
            items.append(("task", str(t.get("title") or ""),
                          float(t.get("window_end") or t.get("remind_at") or 0)))
    for i in range(len(items)):
        for j in range(i + 1, len(items)):
            a, b = items[i], items[j]
            if a[0] == b[0]:
                continue
            ka, kb = _keys(a[1]), _keys(b[1])
            if ka & kb and abs(a[2] - b[2]) < 6 * 3600:
                w("A5-跨库重复", "%s / %s" % (a[0], b[0]),
                  "「%s」与「%s」关键词重叠且时间相近（%s vs %s）" %
                  (a[1][:20], b[1][:20], fmt(a[2]), fmt(b[2])), "P1")


# --------------------------------------------------------------------------
# A6：会话时间参照 —— 上下文里有没有"距上一条多久"
# --------------------------------------------------------------------------
def audit_dialog_gap() -> None:
    db = MEM / "transcript.db"
    if not db.exists():
        w("A6-0", "transcript.db", "库不存在", "P2")
        return
    con = sqlite3.connect("file:%s?mode=ro" % db.as_posix(), uri=True)
    try:
        r = con.execute("SELECT MAX(ts) FROM transcript").fetchone()
        last = float(r[0] or 0)
        gaps = con.execute(
            "SELECT ts FROM transcript WHERE role='user' ORDER BY ts DESC LIMIT 2").fetchall()
    finally:
        con.close()
    if last:
        idle = time.time() - last
        w("A6-信息位", "transcript.db",
          "最后一条消息在 %s（%.1f 小时前）；上下文里不带'距上一条多久'，"
          "跨天断档会被读成'刚才'" % (fmt(last), idle / 3600.0), "P1")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", default="")
    args = ap.parse_args()

    now_utc = datetime.now(timezone.utc)
    audit_cron(now_utc)
    audit_commitments(time.time())
    audit_tasks(time.time())
    audit_events(time.time())
    audit_cross(time.time())
    audit_dialog_gap()

    out = {"generated_at": datetime.now(CST).strftime("%Y-%m-%d %H:%M:%S"),
           "violations": VIOL}
    if args.json:
        Path(args.json).write_text(
            json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")

    print("时间语义体检 %s" % out["generated_at"])
    if not VIOL:
        print("  没有发现违规")
        return 0
    order = {"P0": 0, "P1": 1, "P2": 2}
    for v in sorted(VIOL, key=lambda x: (order.get(x["severity"], 3), x["code"])):
        print("  [%s] %-18s %s" % (v["severity"], v["code"], v["where"]))
        print("        %s" % v["detail"])
    p0 = sum(1 for v in VIOL if v["severity"] == "P0")
    print("\n  合计 %d 条（P0 %d）" % (len(VIOL), p0))
    return 0


if __name__ == "__main__":
    sys.exit(main())
