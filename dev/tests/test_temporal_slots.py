# -*- coding: utf-8 -*-
"""槽位装配的第二组用例：前置/后置/继承/覆盖/具体度优先。

这些句子不是编的，都是从本机 185 条真实事件里摘的，或者按同一类句式改写。
"""
from __future__ import annotations

import json
import pathlib
import sys
from datetime import datetime, timedelta

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]
PLUG = ROOT / "data" / "plugins" / "astrbot_plugin_shihai_behavior"
sys.path.insert(0, str(PLUG))

from temporal.resolver import CST, resolve  # noqa: E402

A = datetime(2026, 11, 13, 17, 35, tzinfo=CST).timestamp()


def _start(iv):
    return datetime.fromtimestamp(iv.start, CST)


def test_postposed_date():
    """日期在时间窗后面也要配上：'9:00到11:30，明天的高数竞赛'
"""
    r = resolve("9:00到11:30，明天的高数竞赛", anchor=A)
    assert r.count == 1 and r.date_inferred is False
    assert _start(r.first).strftime("%m-%d %H:%M") == "11-14 09:00"


def test_inheritance_two_windows_one_date():
    """一个日期管多个窗：第二个窗继承"周三"，不该各自默认为今天。
"""
    r = resolve("周三14:00-16:00高数，17:00-18:00自习", anchor=A)
    assert r.count == 2
    assert [ _start(iv).strftime("%m-%d %H:%M") for iv in r.intervals ] == [
        "11-18 14:00", "11-18 17:00"]


def test_explicit_date_overrides_inheritance():
    """显式新日期必须压过继承。
"""
    r = resolve("周三14:00-16:00高数，明天17:00-18:00自习", anchor=A)
    assert [ _start(iv).strftime("%m-%d %H:%M") for iv in r.intervals ] == [
        "11-18 14:00", "11-14 17:00"]


def test_no_window_sentence_is_not_a_window():
    """'刚刚…明天9:00-11:30' 只有一个窗：刚刚不产区间。
"""
    text = ("刚刚机器人重启后卡bug，鑫鑫确认小满记得聊过的天，"
            "并提到明天9:00-11:30高数竞赛、自己没怎么准备")
    r = resolve(text, anchor=A)
    assert r.count == 1
    assert _start(r.first).strftime("%m-%d %H:%M") == "11-14 09:00"


def test_specificity_beats_nearness():
    """'周二（11月24日）下午五点半'：指名的是 11-24，不是下一个周二。
"""
    anchor = datetime(2026, 11, 20, 7, 38, tzinfo=CST).timestamp()
    r = resolve("周二（11月24日）下午五点半前", anchor=anchor)
    assert r.count == 1
    assert _start(r.first).strftime("%m-%d %H:%M") == "11-24 17:30"


def test_day_plus_session_word():
    """'明天上午9点多'：小时精度，不要假装知道分钟。
"""
    r = resolve("明天上午9点多提醒我", anchor=A)
    assert r.count == 1 and r.first.precision == "hour"
    assert _start(r.first).strftime("%m-%d %H:%M") == "11-14 09:00"


def test_two_points_are_two_windows():
    """动词分隔的双时间点：至少要数成两个窗（语义缺口另记，别静默成一个）。
"""
    anchor = datetime(2026, 11, 5, 23, 44, tzinfo=CST).timestamp()
    r = resolve("说好十一点睡拖到一点", anchor=anchor)
    assert r.count == 2 and r.date_inferred is True


def test_range_not_polluted_by_single():
    """区间里不能再被拆出第二个'单点窗'。
"""
    r = resolve("14：00-16：00", anchor=A)
    assert r.count == 1
    assert r.first.duration == pytest.approx(7200)


def test_status_words_absent_from_render():
    """渲染只给绝对说法，不给'明天/下次'。
"""
    from temporal.resolver import render_human
    r = resolve("明天9:00-11:30", anchor=A)
    txt = render_human(r.first)
    assert "明天" not in txt and txt == "2026-11-14 09:00–11:30"
