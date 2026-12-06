# -*- coding: utf-8 -*-
"""缓存命中率与成本的投影（2026-11-20）。

锚点全部来自实测账单（两天花费明细_1119-1120.xlsx），不做凭空假设：
    11-19  5.8184 元 / 568 笔 / 233 轮
    输入未命中 1,977,657 token → 3.9553 元（2.0 元/百万）
    输入命中     564,480 token → 0.0226 元（0.04 元/百万）
    输出         49,300 token → 0.3944 元（8.0 元/百万）
    → 每笔输入 4,476 token，命中率 22.2%，笔/轮 ≈ 2.44

用法：
    python tools/_cache_projection.py                # 233 轮 + 100 轮两组
    python tools/_cache_projection.py --rounds 100

关键换算：命中价只有未命中的 1/50，所以成本几乎只由"每笔新增多少 token"决定，
静态前缀和历史本身几乎不花钱。这也意味着——**轮数变少不一定变便宜**：
轮数少 → 每笔之间间隔变长 → DeepSeek 缓存约 10 分钟就驱逐（arXiv 2607.19214），
命中率会掉，所以下面同时给出命中率敏感性。
"""
from __future__ import annotations

import argparse

# ---------- 实测锚点 ----------
ROUNDS_BASE = 233            # 11-19 对话轮数
CALLS_BASE = 568             # 11-19 provider 调用笔数
PER_ROUND = CALLS_BASE / ROUNDS_BASE   # ≈ 2.44 笔/轮

OUT_TOK = 49_300
OUT_COST_BASE = OUT_TOK * 8.0 / 1_000_000     # ≈ 0.394 元
OUT_TALK_SHARE = 0.75                          # 对话占输出的 75%（按活动账）

PRICE_MISS = 2.0
PRICE_HIT = 0.04
PRICE_OUT = 8.0

# ---------- 结构参数（来自日志实测）----------
SYSTEM_TOK = 1_950           # system 3,548 字符
TOOLS_FIX_TOK = 6_986        # 固定 28 个，12,703 字符
HIST_MIN_TOK = 660           # 断崖后残留 11 轮
HIST_MAX_TOK = 12_000        # 约 200 轮上限
HIST_PER_ROUND = 60          # 一轮 ≈ 60 token（对话很短）

# 后台固定开销：抖音发作品/搜索、记忆提炼、主动开口等，基本不随对话轮数变。
# 11-19 按活动：抖音 0.83 + 主动发消息 0.02 + 无可见调用 0.83 ≈ 1.5；
# 关思考 + 错峰 + 挪 22:00 后，估 0.35~0.5，取中值。
BG_COST = 0.42


def money(miss: float, hit: float, out: float) -> float:
    return (miss * PRICE_MISS + hit * PRICE_HIT + out * PRICE_OUT) / 1_000_000


def project(rounds: int, hit_override: float | None = None,
            keep_turns: int = 40, drop_turns: int = 30,
            legacy_in: float | None = None) -> dict:
    """legacy_in：现状实测每笔输入（4,476）。传了就按实测口径算，用于 A 行对照。"""
    calls = rounds * PER_ROUND
    hist_avg = min(HIST_MAX_TOK, max(HIST_MIN_TOK, rounds * HIST_PER_ROUND)) / 2
    per_call_in = legacy_in if legacy_in else SYSTEM_TOK + TOOLS_FIX_TOK + hist_avg

    # 断崖次数：从 keep-drop+1=11 长到 keep=40，每 29 轮一次
    cycle = max(1, keep_turns - (keep_turns - drop_turns + 1))
    cliffs = rounds / cycle
    # 每笔未命中 = 本轮新增(≈300) + 冷启动摊薄 + 断崖摊薄
    miss_per_call = 300 + (per_call_in * (1 + cliffs)) / calls

    total_in = per_call_in * calls
    total_miss = miss_per_call * calls
    hit_rate = 1 - total_miss / total_in

    if hit_override is not None:
        hit_rate = hit_override
        total_miss = total_in * (1 - hit_rate)

    out_cost = OUT_COST_BASE * OUT_TALK_SHARE * (rounds / ROUNDS_BASE)
    cost_in = money(total_miss, total_in - total_miss, 0)
    cost_all = cost_in + out_cost + BG_COST
    return {"rounds": rounds, "calls": calls, "in": total_in,
            "hit": hit_rate, "cost_in": cost_in,
            "cost_out": out_cost, "cost_all": cost_all}


def row(r: dict, label: str) -> str:
    return (f"{label:<26}{r['calls']:>6.0f}{r['in']/r['calls']:>10,.0f}"
            f"{r['hit']:>9.1%}{r['cost_in']:>10.3f}{r['cost_out']:>9.3f}"
            f"{r['cost_all']:>10.3f}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--rounds", type=int, nargs="*", default=[233, 100])
    a = ap.parse_args()

    print(f"锚点：{ROUNDS_BASE} 轮 / {CALLS_BASE} 笔，笔/轮 {PER_ROUND:.2f}，"
          f"实测命中 22.2%，后台固定开销按 {BG_COST:.2f} 元/天\n")
    print(f"{'情景':<26}{'笔数':>6}{'每笔输入':>10}{'命中率':>9}{'输入成本':>10}{'输出':>9}{'合计/天':>10}")
    print("-" * 80)

    # 现状对照：直接用实测 4,476 token/笔，不走结构推算
    print(row(project(233, hit_override=0.222, legacy_in=4_476), "A 现状 233 轮"))
    print()
    for n in a.rounds:
        if n == 233:
            print(row(project(n), f"B P0 生效 {n} 轮"))
        else:
            print(row(project(n), f"B P0 生效 {n} 轮"))
            for h in (0.85, 0.70):
                print(row(project(n, hit_override=h),
                          f"   同上但命中掉到 {h:.0%}"))
    print()
    # 如果只改轮数、不改 P0
    for n in a.rounds:
        if n != 233:
            print(row(project(n, hit_override=0.222), f"C 只降轮数不修 P0 {n} 轮"))

    print("\n注：轮数变少 → 请求间隔变长。DeepSeek 缓存约 10 分钟驱逐，")
    print("    233 轮摊在 16 小时约 4 分钟一笔，命中能维持；100 轮约 10 分钟一笔，")
    print("    正好在驱逐边缘，所以 100 轮那一行必须看 85%/70% 两档，不能只看理论值。")


if __name__ == "__main__":
    main()
