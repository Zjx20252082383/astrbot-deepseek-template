# -*- coding: utf-8 -*-
"""时间语义层 L0：区间与关系代数。

这一层只回答两件事，别的什么都不管：
    1) 一个事件占据哪段时间（Interval，绝对 epoch 秒）；
    2) 两段时间的相对关系（Allen 的 13 种基本关系）；
    3) 一组约束是否自相矛盾（STP 差分约束 + 负环）。

为什么必须单独一层（2026-11-27 的结论）：
    之前"今天/明天/几点"的判断散在四个模块里，各自比较数值大小。
    比大小只能回答"谁在前"，回答不了"这两件事是不是打架"——
    体测 13:20 与用户口述的 14:00–16:00 就是这么并存了一整天。
    换成关系谓词 + 约束系统之后，冲突变成可判定、可测试的事实。

约定：
    - 时间戳一律 UTC epoch 秒（float）；时区只在渲染时使用；
    - 精度只许三档：minute / hour / day，精度取"来源里最粗的那一档"，
      渲染不得比存储更细（避免"日级事件显示成 13:20"这种假精确）；
    - 本模块零 IO、零依赖，可单测。
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional, Tuple

PRECISIONS: Tuple[str, ...] = ("minute", "hour", "day")
RANK: Dict[str, int] = {p: i for i, p in enumerate(PRECISIONS)}

ALLEN: Tuple[str, ...] = (
    "before", "after", "meets", "met_by", "overlaps", "overlapped_by",
    "starts", "started_by", "during", "contains", "finishes", "finished_by",
    "equals",
)
INVERSE: Dict[str, str] = {
    "before": "after", "after": "before",
    "meets": "met_by", "met_by": "meets",
    "overlaps": "overlapped_by", "overlapped_by": "overlaps",
    "starts": "started_by", "started_by": "starts",
    "during": "contains", "contains": "during",
    "finishes": "finished_by", "finished_by": "finishes",
    "equals": "equals",
}

# 状态是 (区间, 现在) 的纯函数；override 优先级最高，见事件表 status_ovr
STATUS_UPCOMING = "upcoming"
STATUS_ONGOING = "ongoing"
STATUS_PAST = "past"
STATUS_UNKNOWN = "unknown"


def coarsest(*ps: str) -> str:
    """取最粗的精度：minute + day → day。"""
    best = PRECISIONS[0]
    for p in ps:
        if p in RANK and RANK[p] > RANK[best]:
            best = p
    return best


@dataclass(frozen=True)
class Interval:
    start: float
    end: float
    precision: str = "minute"

    def __post_init__(self) -> None:
        if self.end < self.start:
            raise ValueError("区间 end 不得早于 start：%r" % (self,))
        if self.precision not in RANK:
            raise ValueError("未知精度：%r" % (self.precision,))

    # ---------- 基本量 ----------
    @property
    def duration(self) -> float:
        return float(self.end - self.start)

    @property
    def is_point(self) -> bool:
        """零长度区间（纯时刻，例如"七点半叫我"）。"""
        return self.end == self.start

    def status(self, now: float) -> str:
        """upcoming / ongoing / past —— 只按区间与现在判，不做任何推算。"""
        now = float(now)
        if now < self.start:
            return STATUS_UPCOMING
        if now < self.end:
            return STATUS_ONGOING
        return STATUS_PAST

    def coarsen(self, precision: str) -> "Interval":
        """削到指定精度（只会更粗，不会更细）。day 精度按自然日边界归整。"""
        if RANK[precision] <= RANK[self.precision]:
            return self
        if precision == "hour":
            s = math.floor(self.start / 3600.0) * 3600.0
            e = math.ceil(self.end / 3600.0) * 3600.0
            return Interval(s, e, "hour")
        if precision == "day":
            # 自然日边界要用本地时区，这里交给调用方用 day_bounds() 处理
            raise ValueError("day 精度请用 day_bounds(day_start, day_end)")
        return self

    # ---------- Allen 关系 ----------
    def relation(self, other: "Interval") -> str:
        """两段区间的 Allen 关系；退化区间（点）也有一致的答案。"""
        if self.start <= other.start:
            return _rel_raw(self.start, self.end, other.start, other.end)
        return INVERSE[_rel_raw(other.start, other.end, self.start, self.end)]

    def conflicts(self, other: "Interval") -> bool:
        """两件事是否在时间上打架（重叠即冲突；首尾相接不算）。"""
        return self.relation(other) in (
            "overlaps", "overlapped_by", "during", "contains",
            "starts", "started_by", "finishes", "finished_by", "equals")


def _rel_raw(a_s: float, a_e: float, b_s: float, b_e: float) -> str:
    """Allen 判定内核。调用约定：a_s <= b_s（否则调用方取逆）。"""
    if a_s == b_s:
        if a_e == b_e:
            return "equals"
        return "starts" if a_e < b_e else "started_by"
    # a_s < b_s
    if a_e < b_s:
        return "before"
    if a_e == b_s:
        return "meets"
    if a_e < b_e:
        return "overlaps"
    if a_e == b_e:
        return "finishes"
    return "contains"


# ---------------------------------------------------------------------------
# STP：一组事件能否同时成立
# ---------------------------------------------------------------------------
def stp_inconsistent(
        n: int, edges: Iterable[Tuple[int, int, float]]) -> Optional[List[int]]:
    """差分约束自检：x_to − x_from ≤ c。返回负环上的节点（无冲突返回 None）。

    为什么要这个而不是两两 compare：日程里同时存在"课 16:00 下课""驿站 18:00
    关门""你 14:00–16:00 体测"三条约束时，两两比较只能告诉你"谁先谁后"，
    判断不出"这三条凑在一起还成不成立"。差分约束把所有约束并成一个系统，
    负环就等于"不存在任何一个满足全部约束的时刻安排"——体测那 40 分钟的
    错位在这套模型里会当场变成可判定的冲突。

    实现用 Floyd–Warshall，复杂度 O(n³)；n 是当日事件数（<50），微秒级。
    """
    INF = float("inf")
    dist = [[INF] * n for _ in range(n)]
    for i in range(n):
        dist[i][i] = 0.0
    for u, v, c in edges:
        if 0 <= u < n and 0 <= v < n and float(c) < dist[u][v]:
            dist[u][v] = float(c)
    for k in range(n):
        row_k = dist[k]
        for i in range(n):
            dik = dist[i][k]
            if dik == INF:
                continue
            row_i = dist[i]
            for j in range(n):
                nd = dik + row_k[j]
                if nd < row_i[j]:
                    row_i[j] = nd
    for i in range(n):
        if dist[i][i] < 0:
            return [i]
    return None


def interval_constraints(iv: "Interval", i: int, j: int) -> List[Tuple[int, int, float]]:
    """把一段区间写成两条差分约束：x_j − x_i ≤ dur，x_i − x_j ≤ 0。"""
    dur = iv.duration
    return [(i, j, dur), (j, i, 0.0)]
