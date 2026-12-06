# -*- coding: utf-8 -*-
"""P1-b 槽位装配的验收测试：人工标注集（窗数量 + 端点）。

门槛（用户定的口径，不达标不许进 P2 双写）：
    时间窗数量召回  20/20
    区间端点准确率  ≥ 19/20

跑法（Windows）：
    python -m pytest tests/test_gold_temporal.py -q
"""
from __future__ import annotations

import json
import pathlib
import sys
from datetime import datetime

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]
PLUG = ROOT / "data" / "plugins" / "astrbot_plugin_shihai_behavior"
GOLD = pathlib.Path(__file__).resolve().parent / "data" / "temporal_gold.json"
sys.path.insert(0, str(PLUG))

from temporal.resolver import CST, resolve  # noqa: E402


def _load():
    return json.loads(GOLD.read_text(encoding="utf-8"))["items"]


CASES = _load()


def _run(case):
    anchor = datetime.fromisoformat(case["anchor"]).timestamp()
    return resolve(case["text"], anchor=anchor)


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, CST).isoformat()


def _compare(case, res):
    """返回 (窗数是否正确, 端点是否都对, 差异说明)。"""
    want = case["windows"]
    if len(res.intervals) != len(want):
        return False, False, "窗数 %d != 期望 %d" % (len(res.intervals), len(want))
    bad = []
    for i, (iv, w) in enumerate(zip(res.intervals, want)):
        if _iso(iv.start) != w["start"] or _iso(iv.end) != w["end"] or iv.precision != w["precision"]:
            bad.append("#%d 得到 %s/%s(%s) 期望 %s/%s(%s)" % (
                i, _iso(iv.start), _iso(iv.end), iv.precision,
                w["start"], w["end"], w["precision"]))
    return True, not bad, "；".join(bad)


@pytest.mark.parametrize("case", CASES, ids=[c["id"] for c in CASES])
def test_gold_case(case):
    ok_count, ok_end, why = _compare(case, _run(case))
    assert ok_count, "%s 窗数不对：%s" % (case["id"], why)
    assert ok_end, "%s 端点不对：%s" % (case["id"], why)


def test_gold_gate():
    total = len(CASES)
    count_ok = end_ok = 0
    fails = []
    for case in CASES:
        ok_count, ok_end, why = _compare(case, _run(case))
        count_ok += int(ok_count)
        end_ok += int(ok_end)
        if not (ok_count and ok_end):
            fails.append("%s: %s" % (case["id"], why))
    assert total == 20, "标注集应为 20 条，实际 %d" % total
    assert count_ok == total, "窗数量召回 %d/%d\n%s" % (count_ok, total, "\n".join(fails))
    assert end_ok >= total - 1, "端点准确率 %d/%d\n%s" % (end_ok, total, "\n".join(fails))


def test_inferred_is_flagged():
    """无日期词的句子必须自报 date_inferred，不许静默当成今天。"""
    case = next(c for c in CASES if c["id"] == "E40")
    assert _run(case).date_inferred is True


def test_explicit_date_not_flagged():
    case = next(c for c in CASES if c["id"] == "E43")   # 日期后置
    res = _run(case)
    assert res.date_inferred is False and res.count == 1
