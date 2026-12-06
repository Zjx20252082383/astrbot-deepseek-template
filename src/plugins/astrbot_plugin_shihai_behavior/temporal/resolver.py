# -*- coding: utf-8 -*-
"""时间语义层 L0：唯一的中文时间解析器（single source of truth）。

规矩（写在这里，改代码的人不用再猜）：
    1) 全工程只允许这一个函数把中文时间变数字；旧的三套实现
       （commitments.parse_due_ts / tasks._parse_hm / memory._mem_abs_day）
       逐步转调这里，然后删掉。
    2) 解析不了就明说解析不了：confidence=0，residual 原样带回。
       绝不"猜一个默认值顶上"——历史 bug 里"回退到默认 20 点"就是这么来的。
    3) 区间优先于时刻：'14:00–16:00' 必须出一条 [14:00,16:00] 的区间，
       而不是只取第一个 14:00 把 16:00 丢掉。
    4) 输出全绝对：区间只含 epoch 秒，中文原话进 residual，供审计，不供注入。
    5) 幂等：resolve(render(x)) 收窄回原精度后必须等于 x（property test 保证）。

槽位装配（2026-11-27 重写，原因见 docs/TEMPORAL_ARCH.md「P1-b」）：
    一句话里可以有多个时间窗、多个日期词，逐个整句匹配必然取错。
    所以先把三类记号各扫一遍带位置：日期词、时段词、时间窗；
    再给每个时间窗配日期——**前置优先（继承），无前置取后置（修饰）**，
    都没有就用消息时间并打 date_inferred 标记。
    一条消息几个窗就产出几个区间，顺序即句子顺序（供 (source_msg_id, ordinal) 用）。

已知缺口（明确不做，别让它悄悄进 P2 双写）：
    - 动词分隔的双时间点：「说好十一点睡拖到一点」不是区间，是两个独立事件。
      现在会被当成两个点，其中前者是计划、后者是实际，语义未区分。
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import List, Optional, Tuple

from .interval import Interval

CST = timezone(timedelta(hours=8))

_DAY_OFFSET = {
    "今天": 0, "今日": 0, "今晚": 0, "今早": 0,
    "今夜": 0,
    "明天": 1, "明日": 1, "明早": 1, "明晚": 1,
    "后天": 2, "大后天": 3, "大前天": -3,
    "昨天": -1, "昨晚": -1, "前天": -2,
}
# 自带时段的日偏移词
_DAY_BIAS = {"今晚": "晚上", "明晚": "晚上", "昨晚": "晚上", "今夜": "夜里"}

_PERIOD_HOUR = {
    "凌晨": (0, 6), "早上": (6, 9), "早晨": (6, 9), "清早": (6, 9),
    "上午": (6, 12), "中午": (11, 13), "下午": (12, 18),
    "傍晚": (17, 19), "晚上": (18, 23), "夜里": (19, 24), "晚间": (19, 24),
}
_EVENING_LIKE = {"下午", "傍晚", "晚上", "夜里", "晚间"}

_CN = {"零": 0, "〇": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
       "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
_WD = {"一": 0, "二": 1, "三": 2, "四": 3, "五": 4, "六": 5, "日": 6, "天": 6}

_DASH = "[-~–—－‐至到]"

_RX_FULL_DATE = re.compile(
    r"(?P<y>20\d{2})\s*[-/年]\s*(?P<m>\d{1,2})\s*[-/月]\s*(?P<d>\d{1,2})\s*[日号]?")
_RX_MD = re.compile(r"(?P<m>\d{1,2})\s*月\s*(?P<d>\d{1,2})\s*[日号]")
_RX_MMDD = re.compile(
    r"(?<!\d)(?P<m>\d{1,2})[-/](?P<d>\d{1,2})(?!\d)"
    r"(?=\s*(?:周|星期|礼拜|全天|上午|下午|晚上|早上|中午|凌晨|\d{1,2}\s*[:：]))")
_RX_WEEK = re.compile(r"(?:(?P<rel>[上本下这])\s*)?(?:周|星期|礼拜)\s*(?P<wd>[一二三四五六日天])")
_RX_RANGE_HM = re.compile(
    r"(?P<h1>\d{1,2})\s*[:：]\s*(?P<m1>\d{2})\s*" + _DASH + r"\s*"
    r"(?P<h2>\d{1,2})\s*[:：]\s*(?P<m2>\d{2})")
_RX_RANGE_DIAN = re.compile(
    r"(?P<h1>\d{1,2})\s*点(?P<m1>[0-9]{1,2}|\s*半)?\s*" + _DASH + r"\s*"
    r"(?P<h2>\d{1,2})\s*点(?P<m2>[0-9]{1,2}|\s*半)?")
_RX_SINGLE_HM = re.compile(r"(?P<h>\d{1,2})\s*[:：]\s*(?P<m>\d{2})")
_RX_SINGLE_DIAN = re.compile(
    r"(?P<h>\d{1,2})\s*点(?:\s*(?P<m>\d{1,2})\s*分?|(?P<half>半))?")
_RX_CN_DIAN = re.compile(
    r"(?P<h>[零〇一二两三四五六七八九十]{1,3})\s*点"
    r"(?:\s*(?P<m>[零〇一二两三四五六七八九十]{1,3})\s*分?|(?P<half>半))?")
_RX_VAGUE = re.compile(r"(待会|待会儿|晚点|回头|过会儿|一会儿|等会儿|刚刚|刚才)")
_RX_ALLDAY = re.compile(r"(全天|一整天|一天)")
_RX_FULL_RANGE = re.compile(
    r"(?P<d1>\d{4}-\d{1,2}-\d{1,2})\s*(?P<h1>\d{1,2})[:：](?P<mi1>\d{2})\s*"
    + _DASH + r"\s*"
    r"(?P<d2>\d{4}-\d{1,2}-\d{1,2})\s*(?P<h2>\d{1,2})[:：](?P<mi2>\d{2})")


def cn2int(s: str) -> Optional[int]:
    """中文小整数：七→7，十二→12，二十→20，四十五→45。"""
    s = str(s or "").strip()
    if not s:
        return None
    if "十" in s:
        a, _, b = s.partition("十")
        tens = _CN.get(a, 1) if a else 1
        ones = _CN.get(b, 0) if b else 0
        return tens * 10 + ones
    if len(s) == 1:
        return _CN.get(s)
    return None


@dataclass
class Resolution:
    """一次解析的结果。confidence=0 表示没认出，调用方必须自己决定兜底。"""
    intervals: List[Interval] = field(default_factory=list)
    confidence: float = 0.0
    consumed: Tuple[str, ...] = ()
    reason: str = ""
    residual: str = ""
    date_inferred: bool = False   # True = 句中没有任何日期词，日期来自消息时间

    @property
    def ok(self) -> bool:
        return bool(self.intervals) and self.confidence > 0.0

    @property
    def first(self) -> Optional[Interval]:
        return self.intervals[0] if self.intervals else None

    @property
    def count(self) -> int:
        return len(self.intervals)


def _locate(anchor: float) -> datetime:
    return datetime.fromtimestamp(float(anchor), CST)


def _day_bounds(day: datetime) -> Tuple[float, float]:
    t0 = day.timestamp()
    return t0, t0 + 86400.0


def _hm(h: int, m: int, period: Optional[str]) -> Tuple[int, int]:
    if period in _EVENING_LIKE and h < 12:
        h += 12
    elif period == "中午" and h < 12:
        h += 12
    elif period == "凌晨" and h >= 13:
        h -= 12
    return min(max(h, 0), 23), min(max(m, 0), 59)


def _period_of(text: str) -> Optional[str]:
    for word in _PERIOD_HOUR:
        if word in text:
            return word
    return None


# ---------------------------------------------------------------- 记号扫描

def _weekday_day(base: datetime, rel: Optional[str], wd: int) -> datetime:
    """把「周三」落到具体的自然日。按"周"对齐，不按天数偏移。

    周五说「下周三」是 5 天后（下周的周三），不是 12 天后；
    差一天在日程上就是事故，这条规则单独写、单独测。
    """
    mon = base - timedelta(days=base.weekday())
    if rel == "下":
        day_dt = mon + timedelta(days=7 + wd)
    elif rel == "上":
        day_dt = mon - timedelta(days=7) + timedelta(days=wd)
    elif rel in ("本", "这"):
        day_dt = mon + timedelta(days=wd)
    else:
        delta = (wd - base.weekday()) % 7 or 7
        day_dt = base + timedelta(days=delta)
    return day_dt.replace(hour=0, minute=0, second=0, microsecond=0)


def _date_tokens(s: str, base: datetime) -> List[dict]:
    """带位置的日期词。重叠的丢弃（长写法优先）。"""
    cands: List[dict] = []

    for m in _RX_FULL_DATE.finditer(s):
        try:
            day = datetime(int(m.group("y")), int(m.group("m")), int(m.group("d")),
                           tzinfo=CST)
        except ValueError:
            continue
        cands.append({"pos": m.start(), "end": m.end(), "day": day,
                      "text": m.group(0), "bias": None, "spec": 3})
    for m in _RX_MD.finditer(s):
        cands.append({"pos": m.start(), "end": m.end(),
                      "day": _locate_month_day(base, int(m.group("m")), int(m.group("d"))),
                      "text": m.group(0), "bias": None, "spec": 2})
    for m in _RX_MMDD.finditer(s):
        cands.append({"pos": m.start(), "end": m.end(),
                      "day": _locate_month_day(base, int(m.group("m")), int(m.group("d"))),
                      "text": m.group(0), "bias": None, "spec": 2})
    for m in _RX_WEEK.finditer(s):
        wd = _WD.get(m.group("wd"))
        if wd is None:
            continue
        cands.append({"pos": m.start(), "end": m.end(),
                      "day": _weekday_day(base, m.group("rel"), wd),
                      "text": m.group(0), "bias": None, "spec": 1})
    # 日偏移词：按位置扫，长词优先（"大后天" 先于 "后天"）
    words = sorted(_DAY_OFFSET, key=len, reverse=True)
    for word in words:
        for mm in re.finditer(re.escape(word), s):
            cands.append({"pos": mm.start(), "end": mm.end(),
                          "day": (base + timedelta(days=_DAY_OFFSET[word])).replace(
                              hour=0, minute=0, second=0, microsecond=0),
                          "text": word, "bias": _DAY_BIAS.get(word), "spec": 1})

    return _dedupe_spans(cands)


def _locate_month_day(base: datetime, month: int, day: int) -> datetime:
    try:
        dt = base.replace(month=month, day=day, hour=0, minute=0,
                          second=0, microsecond=0)
    except ValueError:
        return base.replace(hour=0, minute=0, second=0, microsecond=0)
    if (dt - base).days < -180:      # 说了个很久以前的月日，按明年算
        try:
            dt = dt.replace(year=dt.year + 1)
        except ValueError:
            pass
    return dt


def _dedupe_spans(toks: List[dict]) -> List[dict]:
    """同一处被两种写法识别时只留一个（起点早的、写法长的优先）。"""
    keep: List[dict] = []
    for t in sorted(toks, key=lambda x: (x["pos"], -(x["end"] - x["pos"]))):
        if any(not (t["end"] <= k["pos"] or t["pos"] >= k["end"]) for k in keep):
            continue
        keep.append(t)
    return sorted(keep, key=lambda x: x["pos"])


def _period_tokens(s: str) -> List[dict]:
    toks = []
    for word in sorted(_PERIOD_HOUR, key=len, reverse=True):
        for m in re.finditer(re.escape(word), s):
            toks.append({"pos": m.start(), "end": m.end(), "word": word})
    return _dedupe_spans(toks)


def _window_tokens(s: str) -> List[dict]:
    """带位置的时间窗。区间写法优先于单点（同一处只留一个）。"""
    cands: List[Tuple[int, int, int, dict]] = []   # (pos, end, 优先级, 数据)

    for m in _RX_RANGE_HM.finditer(s):
        cands.append((m.start(), m.end(), 0, {
            "kind": "range_hm", "h1": int(m.group("h1")), "m1": int(m.group("m1")),
            "h2": int(m.group("h2")), "m2": int(m.group("m2")),
            "prec": "minute", "text": m.group(0)}))
    for m in _RX_RANGE_DIAN.finditer(s):
        cands.append((m.start(), m.end(), 1, {
            "kind": "range_dian", "h1": int(m.group("h1")),
            "m1": _min_of(m.group("m1")), "h2": int(m.group("h2")),
            "m2": _min_of(m.group("m2")),
            "prec": "minute" if (_min_of(m.group("m1")) or _min_of(m.group("m2"))) else "hour",
            "text": m.group(0)}))
    for m in _RX_SINGLE_HM.finditer(s):
        cands.append((m.start(), m.end(), 2, {
            "kind": "point", "h1": int(m.group("h")), "m1": int(m.group("m")),
            "h2": int(m.group("h")), "m2": int(m.group("m")),
            "prec": "minute", "text": m.group(0)}))
    for m in _RX_SINGLE_DIAN.finditer(s):
        mi = 30 if m.group("half") else (int(m.group("m")) if m.group("m") else 0)
        cands.append((m.start(), m.end(), 2, {
            "kind": "point", "h1": int(m.group("h")), "m1": mi,
            "h2": int(m.group("h")), "m2": mi,
            "prec": "hour" if not m.group("m") and not m.group("half") else "minute",
            "text": m.group(0)}))
    for m in _RX_CN_DIAN.finditer(s):
        h = cn2int(m.group("h"))
        if h is None:
            continue
        mi = 30 if m.group("half") else (cn2int(m.group("m")) or 0 if m.group("m") else 0)
        cands.append((m.start(), m.end(), 3, {
            "kind": "point", "h1": h, "m1": mi, "h2": h, "m2": mi,
            "prec": "hour" if not m.group("m") and not m.group("half") else "minute",
            "text": m.group(0)}))

    keep: List[Tuple[int, int, int, dict]] = []
    for c in sorted(cands, key=lambda x: (x[0], x[2], -(x[1] - x[0]))):
        if any(not (c[1] <= k[0] or c[0] >= k[1]) for k in keep):
            continue
        keep.append(c)
    return [dict(c[3], pos=c[0], end=c[1]) for c in sorted(keep, key=lambda x: x[0])]


def _min_of(v: Optional[str]) -> int:
    if not v:
        return 0
    v = v.strip()
    return 30 if v == "半" else int(v)


def _nearest_before(toks: List[dict], pos: int) -> Optional[dict]:
    best = None
    for t in toks:
        if t["pos"] <= pos and (best is None or t["pos"] > best["pos"]):
            best = t
    return best


def _nearest_after(toks: List[dict], pos: int) -> Optional[dict]:
    best = None
    for t in toks:
        if t["pos"] >= pos and (best is None or t["pos"] < best["pos"]):
            best = t
    return best


def _pick_date(date_toks: List[dict], pos: int) -> Optional[dict]:
    """前置优先（继承语义），没有就取后置（修饰语义），都没有返回 None。

    同一侧有多个候选时**先看具体度、再看远近**：'周二（11月24日）下午五点半'
    里两个日期词都在窗口前面，最近的是"周二"，但真正指名的是"11月24日"，
    只按"最近"取会把日子过成周二的下一次——差一天就是事故。
    """
    def _score(t):
        return t.get("spec", 1)

    before = [t for t in date_toks if t["pos"] <= pos]
    after = [t for t in date_toks if t["pos"] > pos]
    pool = before or after
    if not pool:
        return None
    return max(pool, key=lambda t: (_score(t), t["pos"] if before else -t["pos"]))


def _pick_period(period_toks: List[dict], pos: int) -> Optional[str]:
    tok = _nearest_before(period_toks, pos) or _nearest_after(period_toks, pos)
    return tok["word"] if tok else None


# ---------------------------------------------------------------- 装配

def resolve(text: str, anchor: Optional[float] = None, *,
            default_span_minutes: int = 120,
            allow_point: bool = False) -> Resolution:
    """把一句中文里的时间说法折成一个或多个区间。

    anchor：这句话"被说出/被写下"的时刻（epoch 秒），相对时间的基准点。
            不传则用当前时间——只在人工调试时这么用，线上必须显式传。
    返回的 intervals 按句中顺序排列；一句话几个时间窗就是几个区间。
    """
    s = str(text or "")
    if not s.strip():
        return Resolution(residual=s, reason="空文本")
    anchor = float(anchor if anchor is not None else time.time())
    base = _locate(anchor)

    # ---------- 0) 跨日区间：两端都带日期 ----------
    # 跨零点的长区间（夜班、通宵）只有这种写法能无损往返，先截住。
    m = _RX_FULL_RANGE.search(s)
    if m:
        try:
            start = datetime.strptime(
                "%s %s:%s" % (m.group("d1"), m.group("h1"), m.group("mi1")),
                "%Y-%m-%d %H:%M").replace(tzinfo=CST)
            end = datetime.strptime(
                "%s %s:%s" % (m.group("d2"), m.group("h2"), m.group("mi2")),
                "%Y-%m-%d %H:%M").replace(tzinfo=CST)
        except ValueError:
            return Resolution(residual=s, reason="非法区间 %s" % m.group(0))
        if end <= start:
            return Resolution(residual=s, reason="区间结束不晚于开始")
        return Resolution(
            intervals=[Interval(start.timestamp(), end.timestamp(), "minute")],
            confidence=1.0,
            consumed=(m.group(0),),
            reason="跨日时间窗",
            residual=s)

    date_toks = _date_tokens(s, base)
    period_toks = _period_tokens(s)
    wins = _window_tokens(s)

    # ---------- 1) 有时间窗：逐窗配日期 ----------
    if wins:
        intervals: List[Interval] = []
        consumed: List[str] = []
        inferred = False
        parts: List[str] = []

        for w in wins:
            dtok = _pick_date(date_toks, w["pos"])
            if dtok is None:
                day = base.replace(hour=0, minute=0, second=0, microsecond=0)
                bias = None
                inferred = True
                date_note = "无日期词，按消息当天"
            else:
                day = dtok["day"]
                bias = dtok.get("bias")
                date_note = dtok["text"]
                consumed.append(dtok["text"])

            period = _pick_period(period_toks, w["pos"]) or bias
            h1, m1 = _hm(w["h1"], w["m1"], period)
            h2, m2 = _hm(w["h2"], w["m2"], period)

            start = day.replace(hour=h1, minute=m1)
            if (h2, m2) == (h1, m1):
                span = 0 if allow_point else max(0, int(default_span_minutes)) * 60
                end = start + timedelta(seconds=span)
            else:
                end = day.replace(hour=h2, minute=m2)
                if end <= start:                  # 跨零点：23:00–1:00
                    end = end + timedelta(days=1)

            intervals.append(Interval(start.timestamp(), end.timestamp(), w["prec"]))
            consumed.append(w["text"])
            parts.append("%s(%s %02d:%02d–%02d:%02d)" % (
                date_note, day.strftime("%m-%d"), h1, m1, h2, m2))

        return Resolution(
            intervals=intervals,
            confidence=0.85 if inferred else 1.0,
            consumed=tuple(consumed),
            reason="槽位装配：%d 个时间窗｜%s" % (len(intervals), "；".join(parts)),
            residual=s,
            date_inferred=inferred)

    # ---------- 2) 没有时间窗：只有日期 / 只有时段 / 含糊 / 认不出 ----------
    all_day = bool(_RX_ALLDAY.search(s))
    dtok = date_toks[0] if date_toks else None
    day = dtok["day"] if dtok else base.replace(hour=0, minute=0, second=0, microsecond=0)
    inferred = dtok is None
    # 无时间窗时不套用「今晚/明晚」自带的时段偏置：
    # 「昨晚那点水流声」只是指着那一天，不该被扩成 18:00–23:59 的窗口。
    period = _pick_period(period_toks, len(s))

    if period is not None:
        lo, hi = _PERIOD_HOUR[period]
        start = day.replace(hour=lo)
        end = day.replace(hour=min(hi, 23), minute=59)
        return Resolution(
            intervals=[Interval(start.timestamp(), end.timestamp(), "hour")],
            confidence=0.6,
            consumed=(period,),
            reason="只有时段词（%s），按 %d–%d 点取" % (period, lo, hi),
            residual=s,
            date_inferred=inferred)

    if all_day or dtok is not None:
        t0, t1 = _day_bounds(day)
        return Resolution(
            intervals=[Interval(t0, t1, "day")],
            confidence=0.9 if all_day else (0.75 if dtok else 0.6),
            consumed=((dtok["text"] if dtok else "") + ("全天" if all_day else ""),),
            reason="只有日期，按自然日取" if not all_day else "全天",
            residual=s,
            date_inferred=inferred)

    m = _RX_VAGUE.search(s)
    if m:
        return Resolution(
            intervals=[Interval(anchor, anchor + 3 * 3600.0, "hour")],
            confidence=0.35,
            consumed=(m.group(0),),
            reason="含糊说法，按 3 小时窗口估",
            residual=s,
            date_inferred=True)

    return Resolution(residual=s, reason="没有可识别的时间")


def resolve_all(text: str, anchor: Optional[float] = None, **kw) -> Resolution:
    """语义等价于 resolve()：多窗时返回全部区间。留作显式入口，便于调用方表态。"""
    return resolve(text, anchor, **kw)


def render_human(iv: Interval, tz=CST) -> str:
    """把区间渲染成绝对文本——**永不输出相对说法**。

    精度不到分钟就不显示分钟（日级事件不显示 13:20 这种假精确）。
    """
    dt = datetime.fromtimestamp(iv.start, tz)
    if iv.precision == "day":
        return dt.strftime("%Y-%m-%d") + " 全天"
    end = datetime.fromtimestamp(iv.end, tz)
    # 跨零点的区间必须把结束日期也写出来，否则重新解析会被当成"同一天的 0 点"
    if end.date() != dt.date():
        return "%s–%s" % (dt.strftime("%Y-%m-%d %H:%M"), end.strftime("%Y-%m-%d %H:%M"))
    return "%s–%s" % (dt.strftime("%Y-%m-%d %H:%M"), end.strftime("%H:%M"))


def status_label(iv: Interval, now: float, tz=CST) -> str:
    """给模型看的结论词：不给时刻表，只给"过没过、还有多久"。"""
    st = iv.status(now)
    if st == "ongoing":
        return "正在进行"
    dt = datetime.fromtimestamp(iv.start if st == "upcoming" else iv.end, tz)
    if st == "upcoming":
        gap = iv.start - now
        if gap < 3600:
            return "还有 %d 分钟" % max(1, int(gap // 60))
        if gap < 86400:
            return "今天 %s" % dt.strftime("%H:%M")
        return "还有 %d 天" % int(gap // 86400)
    gap = now - iv.end
    if gap < 3600:
        return "刚结束 %d 分钟" % max(1, int(gap // 60))
    if gap < 86400:
        return "今天早些时候结束"
    return "已结束 %d 天" % int(gap // 86400)


