# -*- coding: utf-8 -*-
"""承诺账的双戳改造验收：start_ts/end_ts、anchor、迁移幂等。

不碰线上库：每个用例都在临时文件上跑。
"""
from __future__ import annotations

import json
import pathlib
import sys
import time

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]
PLUG = ROOT / "data" / "plugins" / "astrbot_plugin_shihai_behavior"
sys.path.insert(0, str(PLUG))

import modules.commitments as C  # noqa: E402

T = time.mktime
D29_14 = T((2026, 11, 29, 14, 0, 0, 0, 0, -1))
D29_16 = T((2026, 11, 29, 16, 0, 0, 0, 0, -1))


@pytest.fixture()
def ledger(tmp_path):
    rows = [
        {"cid": "cm:6707e0388854", "tag": "owner", "text": "提醒我周日体测",
         "due_ts": 1795843200.0, "due_text": "明天13点20分",
         "kind": "promise", "status": "open", "created_ts": 1795759804.8},
        {"cid": "cm:testrel", "tag": "owner", "text": "叫鑫鑫起床",
         "due_ts": T((2026, 11, 13, 7, 30, 0, 0, 0, -1)),
         "due_text": "明天早上7:30", "kind": "promise", "status": "open",
         "created_ts": T((2026, 11, 12, 22, 0, 0, 0, 0, -1))},
        {"cid": "cm:testwk", "tag": "owner", "text": "图书馆前台值班",
         "due_ts": T((2026, 11, 24, 17, 30, 0, 0, 0, -1)),
         "due_text": "每周二晚17:30", "kind": "plan", "status": "open",
         "created_ts": T((2026, 11, 20, 8, 0, 0, 0, 0, -1)), "repeat": "weekly"},
    ]
    p = tmp_path / "commitments.json"
    p.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
    return C.CommitmentLedger(p)


def test_known_fix_bodytest(ledger):
    it = ledger.items["cm:6707e0388854"]
    assert it.due_ts == pytest.approx(D29_14, abs=1)
    assert it.end_ts == pytest.approx(D29_16, abs=1)
    assert it.due_text == "11-29 周日 14:00-16:00"
    assert it.fix_note.startswith("known:")


def test_relative_text_becomes_absolute(ledger):
    it = ledger.items["cm:testrel"]
    assert "明天" not in it.due_text
    assert it.due_text.startswith("11-13 周")
    # 值没有漂：绝对化只改写法，不改日期
    assert it.due_ts == pytest.approx(T((2026, 11, 13, 7, 30, 0, 0, 0, -1)), abs=1)


def test_weekly_template_untouched(ledger):
    it = ledger.items["cm:testwk"]
    assert it.repeat == "weekly"
    assert "每周" in it.due_text      # 模板不是实例，绝不能被钉成某一天


def test_repair_is_idempotent(tmp_path):
    rows = [{"cid": "cm:testrel", "tag": "owner", "text": "起床",
             "due_ts": T((2026, 11, 13, 7, 30, 0, 0, 0, -1)),
             "due_text": "明天早上7:30", "kind": "promise", "status": "open",
             "created_ts": T((2026, 11, 12, 22, 0, 0, 0, 0, -1))}]
    p = tmp_path / "c.json"
    p.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
    a = C.CommitmentLedger(p)
    first = {k: (v.due_ts, v.end_ts, v.due_text) for k, v in a.items.items()}
    b = C.CommitmentLedger(p)          # 第二次按落盘结果重读
    second = {k: (v.due_ts, v.end_ts, v.due_text) for k, v in b.items.items()}
    assert first == second


def test_remember_range_writes_two_stamps(tmp_path):
    p = tmp_path / "c2.json"
    L = C.CommitmentLedger(p)
    ok, msg = L.remember("owner", "提醒我明天体测", "明天14:00-16:00", "t")
    assert ok, msg
    it = list(L.items.values())[-1]
    assert it.end_ts > it.due_ts > 0
    assert it.end_ts - it.due_ts == pytest.approx(7200, abs=1)
    assert "–" in it.due_text or "-" in it.due_text


def test_overdue_uses_end_not_start(ledger):
    mid = D29_14 + 3600          # 15:00，事情还在进行
    assert "cm:6707e0388854" not in [x.cid for x in ledger.overdue("owner", mid)]
    after = D29_16 + 3600        # 17:00，确实结束了
    assert "cm:6707e0388854" in [x.cid for x in ledger.overdue("owner", after)]


def test_pending_reminder_anchor_start(ledger):
    now = D29_14 - 3600          # 13:00，lead=1h → 正好进窗口
    ids = [x.cid for x in ledger.pending_reminders(now, lead=3600)]
    assert "cm:6707e0388854" in ids


def test_pending_reminder_anchor_end(tmp_path):
    p = tmp_path / "c3.json"
    L = C.CommitmentLedger(p)
    L.add("owner", "问问他体测完了没", D29_14, end_ts=D29_16, anchor="end",
          due_text="11-29 周日 14:00-16:00")
    cid = list(L.items)[-1]
    before_end = D29_16 - 600
    assert cid not in [x.cid for x in L.pending_reminders(before_end, lead=3600)]
    after_end = D29_16 + C.END_ANCHOR_LAG_SEC + 60
    assert cid in [x.cid for x in L.pending_reminders(after_end, lead=3600)]


def test_render_due_text_keeps_range():
    """due_text 的写法必须能把整段念出来（main._due_label 会原样用它）。
"""
    txt = C.render_due_text(D29_14, D29_16, "minute")
    assert txt == "11-29 周日 14:00-16:00"
