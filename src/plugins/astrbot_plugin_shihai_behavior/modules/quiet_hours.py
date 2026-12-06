"""错峰闸门：把「用户不在等结果」的后台调用挪到闲时段（22:00–08:00）。

依据（阿里云百炼 deepseek-v4.1-flash-1017 官方价，2026-11-20 核对）：
    计费类型            闲时    忙时
    输入（缓存未命中）  1.00    2.00   元/百万
    输出                4.00    8.00   元/百万
    输入（缓存命中）    0.02    0.04   元/百万
  时段：忙时 08:00–22:00，闲时 22:00–次日 08:00。

为什么值得单独建模块：11-19 实测 6.0848 元里 **98.1%** 落在忙时
（忙时 6.0720 / 闲时 0.1199）。同一笔调用挪到 22 点后价格直接减半，
是当前唯一「不改代码逻辑、只改什么时候跑」就能拿到的折扣。

与 behavior/tasks.py 里已有的 `_is_quiet` 是什么关系——**语义相反，不能合并**：
  · `_is_quiet(now)`：夜间免打扰，指的是「别吵醒人」，用于拦主动消息的**发送**。
  · 本模块 `is_quiet(now)`：闲时段，指的是「这时便宜」，用于放行后台任务的**执行**。
同一个 22 点，前者说「闭嘴」，后者说「现在干活正好」。合并会把两件事搅成一件。

边界（写入时已核对）：
1. **对话链路永不延后**。用户发了消息就在等回复，延后 = 用户追问 = 多花一整轮
   忙时全价（输入 2.0 + 输出 8.0），比省下的还贵。本模块只给主动/后台任务用。
2. **抖音发作品不能挪**（post_douyin / submit_douyin_code）。用户发完在等结果，
   异步会触发「发了吗」的追问。刷推荐、回评论可以挪，发作品不行。
3. 缓存命中按**调用时刻**计价，与时段无关；前缀能不能跨 22 点边界继续命中，
   取决于上游是否按 prefix 保留缓存——这一点 11-19 闲时样本太少（仅 3 行），
   未验证，留待探针（见 tools/_probe_after_restart.py 的 quiet 分组）。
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
    """当前是否在忙时段（贵）。"""
    return PEAK_START <= _hour(ts) < PEAK_END


def is_quiet(ts: float | None = None) -> bool:
    """当前是否在闲时段（便宜）。与 is_peak 严格互补。"""
    return not is_peak(ts)


def seconds_to_quiet(ts: float | None = None) -> float:
    """距离下一个闲时段起点还有多少秒。已在闲时返回 0。"""
    now = time.time() if ts is None else ts
    h = _hour(now)
    if not is_peak(now):
        return 0.0
    lt = time.localtime(now)
    # 今天 22:00 的绝对秒数
    today_start = time.mktime(
        (lt.tm_year, lt.tm_mon, lt.tm_mday, QUIET_START, 0, 0, 0, 0, -1))
    if today_start <= now:
        # 理论上不会走到（22 点后已算闲时），留作防御
        today_start += 86400
    return max(0.0, today_start - now)


def describe(ts: float | None = None) -> str:
    """一行可读状态，给日志用。"""
    now = time.time() if ts is None else ts
    if is_quiet(now):
        return f"闲时（{QUIET_START:02d}:00–{QUIET_END:02d}:00，单价 1/2）"
    return (f"忙时（{PEAK_START:02d}:00–{PEAK_END:02d}:00，全价），"
            f"距闲时 {seconds_to_quiet(now) / 3600:.1f} 小时")
