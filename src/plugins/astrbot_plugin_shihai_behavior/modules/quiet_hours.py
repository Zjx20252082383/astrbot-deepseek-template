"""闲时闸门：把不急的后台调用挪到 22:00–次日 8:00，这段单价更低。

只用于主动行为和后台任务。对话回复、抖音发作品不能延后——用户在等结果，
延后只会多一轮追问。刷推荐、回评论这类可以挪。

和 behavior/tasks.py 的 `_is_quiet` 语义相反，别合并：那个是夜间免打扰、
拦主动消息的发送；这个是闲时计价、放行后台任务的执行。
"""

from __future__ import annotations

import time

# 忙时段：[PEAK_START, PEAK_END) 小时，本地时区。
PEAK_START = 8
PEAK_END = 22

# 闲时窗口恰好是忙时的补集：22→次日 8。
QUIET_START = PEAK_END
QUIET_END = PEAK_START


def _hour(ts: float | None = None) -> int:
    return time.localtime(time.time() if ts is None else ts).tm_hour


def is_peak(ts: float | None = None) -> bool:
    """当前是否在忙时段（贵）。
"""
    return PEAK_START <= _hour(ts) < PEAK_END


def is_quiet(ts: float | None = None) -> bool:
    """当前是否在闲时段（便宜）。与 is_peak 严格互补。
"""
    return not is_peak(ts)


def seconds_to_quiet(ts: float | None = None) -> float:
    """距离下一个闲时段起点还有多少秒。已在闲时返回 0。
"""
    now = time.time() if ts is None else ts
    h = _hour(now)
    if not is_peak(now):
        return 0.0
    lt = time.localtime(now)
    # 今天 22:00 的绝对秒数
    today_start = time.mktime(
        (lt.tm_year, lt.tm_mon, lt.tm_mday, QUIET_START, 0, 0, 0, 0, -1))
    if today_start <= now:
        # 22 点后 is_peak 已为假，正常进不来；兜底顺延一天
        today_start += 86400
    return max(0.0, today_start - now)


def describe(ts: float | None = None) -> str:
    """一行可读状态，给日志用。
"""
    now = time.time() if ts is None else ts
    if is_quiet(now):
        return f"闲时（{QUIET_START:02d}:00–{QUIET_END:02d}:00，单价 1/2）"
    return (f"忙时（{PEAK_START:02d}:00–{PEAK_END:02d}:00，全价），"
            f"距闲时 {seconds_to_quiet(now) / 3600:.1f} 小时")
