# -*- coding: utf-8 -*-
"""Temporal Core 测试：关系代数、STP、解析器幂等与真实语料。

跑法（Windows）：
    python -m pytest tests/test_temporal.py -q
"""
from __future__ import annotations

import pathlib
import sys
from datetime import datetime, timedelta

import pytest
from hypothesis import given, settings, strategies as st

ROOT = (pathlib.Path(__file__).resolve().parents[2]
        / "data" / "plugins" / "astrbot_plugin_shihai_behavior")
sys.path.insert(0, str(ROOT))

from temporal.interval import (  # noqa: E402
    ALLEN, INVERSE, Interval, coarsest, stp_inconsistent,
)
from temporal.resolver import (  # noqa: E402
    CST, cn2int, render_human, resolve, status_label,
)

ANCHOR = datetime(2026, 11, 27, 14, 10, tzinfo=CST).timestamp()


def ts(y, m, d, hh=0, mm=0) -> float:
    return datetime(y, m, d, hh, mm, tzinfo=CST).timestamp()


@st.composite
def _pairs(draw):
    a_s = draw(st.integers(min_value=0, max_value=1000))
    a_d = draw(st.integers(min_value=0, max_value=300))
    b_s = draw(st.integers(min_value=0, max_value=1000))
    b_d = draw(st.integers(min_value=0, max_value=300))
    return (Interval(float(a_s), float(a_s + a_d)),
            Interval(float(b_s), float(b_s + b_d)))


@settings(max_examples=200, deadline=None)
@given(_pairs())
def test_relation_total_and_inverse(pair):
    a, b = pair
    rel = a.relation(b)
    assert rel in ALLEN
    assert b.relation(a) == INVERSE[rel]


def test_allen_known_cases():
    a = Interval(0, 10)
    assert a.relation(Interval(20, 30)) == "before"
    assert a.relation(Interval(10, 20)) == "meets"
    assert a.relation(Interval(5, 15)) == "overlaps"
    assert a.relation(Interval(0, 15)) == "starts"
    assert a.relation(Interval(2, 8)) == "contains"
    assert a.relation(Interval(-5, 15)) == "during"
    assert a.relation(Interval(0, 10)) == "equals"
    assert a.relation(Interval(-5, 0)) == "met_by"


def test_conflicts_symmetric():
    a, b = Interval(0, 10), Interval(5, 15)
    assert a.conflicts(b) and b.conflicts(a)
    assert not Interval(0, 10).conflicts(Interval(10, 20))


def test_stp_consistent_chain():
    edges = [(0, 1, 1000.0), (1, 2, 600.0), (0, 2, 1600.0)]
    assert stp_inconsistent(3, edges) is None


def test_stp_detects_negative_cycle():
    assert stp_inconsistent(2, [(0, 1, 10.0), (1, 0, -20.0)]) is not None


def test_bodytest_conflict_is_detectable():
    wrong = Interval(ts(2026, 11, 28, 13, 20), ts(2026, 11, 28, 15, 20))
    user = Interval(ts(2026, 11, 28, 14, 0), ts(2026, 11, 28, 16, 0))
    assert wrong.conflicts(user)


@pytest.mark.parametrize("text,start,end,prec", [
    ("明天上午9:00-11:30数学竞赛",
     ts(2026, 11, 28, 9, 0), ts(2026, 11, 28, 11, 30), "minute"),
    ("明天下午14:00–16:00体测",
     ts(2026, 11, 28, 14, 0), ts(2026, 11, 28, 16, 0), "minute"),
    ("14：00-16：00",
     ts(2026, 11, 27, 14, 0), ts(2026, 11, 27, 16, 0), "minute"),
    ("今晚八点提醒对进度",
     ts(2026, 11, 27, 20, 0), ts(2026, 11, 27, 22, 0), "hour"),
    ("下周三晚上八点",
     ts(2026, 12, 2, 20, 0), ts(2026, 12, 2, 22, 0), "hour"),
])
def test_resolve_real_phrases(text, start, end, prec):
    r = resolve(text, anchor=ANCHOR)
    assert r.ok, "%s -> %s" % (text, r.reason)
    assert r.first.start == pytest.approx(start, abs=1)
    assert r.first.end == pytest.approx(end, abs=1)
    assert r.first.precision == prec


def test_range_is_one_interval():
    r = resolve("14:00–16:00", anchor=ANCHOR)
    assert len(r.intervals) == 1
    assert r.first.duration == pytest.approx(2 * 3600)


def test_no_guessing():
    r = resolve("我们聊聊吧", anchor=ANCHOR)
    assert not r.intervals and r.confidence == 0.0


def test_day_precision():
    r = resolve("11月30日", anchor=ANCHOR)
    assert r.first.precision == "day"
    assert r.first.duration == pytest.approx(86400)


def test_point_mode():
    r = resolve("明天13点20分", anchor=ANCHOR, allow_point=True)
    assert r.first.is_point
    assert render_human(r.first).endswith("13:20")


def test_cn_numbers():
    assert cn2int("七") == 7
    assert cn2int("十二") == 12
    assert cn2int("四十五") == 45
    assert cn2int("二十") == 20


def test_status_label_hides_clock_for_day_items():
    iv = resolve("11月30日", anchor=ANCHOR).first
    assert ":" not in status_label(iv, ANCHOR)


@settings(max_examples=120, deadline=None)
@given(st.integers(0, 300 * 1440), st.integers(1, 1440))
def test_roundtrip_minute(day_min, span_min):
    start = ts(2026, 1, 1) + day_min * 60
    iv = Interval(start, start + span_min * 60, "minute")
    back = resolve(render_human(iv), anchor=start)
    assert back.ok
    assert back.first.start == pytest.approx(iv.start, abs=1)
    assert back.first.end == pytest.approx(iv.end, abs=1)


@settings(max_examples=60, deadline=None)
@given(st.integers(0, 300), st.integers(1, 20))
def test_roundtrip_hour(days, hours):
    start = ts(2026, 1, 1) + days * 86400 + 6 * 3600
    iv = Interval(start, start + hours * 3600, "hour")
    back = resolve(render_human(iv), anchor=start)
    assert back.ok
    assert back.first.start == pytest.approx(iv.start, abs=1)
    assert back.first.end == pytest.approx(iv.end, abs=1)


@settings(max_examples=40, deadline=None)
@given(st.integers(0, 300))
def test_roundtrip_day(days):
    t0 = (datetime(2026, 1, 1, tzinfo=CST) + timedelta(days=days)).timestamp()
    iv = Interval(t0, t0 + 86400, "day")
    back = resolve(render_human(iv), anchor=t0)
    assert back.ok and back.first.precision == "day"
    assert back.first.start == pytest.approx(iv.start, abs=1)
    assert back.first.end == pytest.approx(iv.end, abs=1)


def test_coarsest_is_widest():
    assert coarsest("minute", "day") == "day"
    assert coarsest("hour", "minute") == "hour"
