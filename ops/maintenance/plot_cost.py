#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""画成本节的两张图：账单按日消耗、缓存命中率。

    python scripts\\plot_cost.py

输出到 paper/media/ ，供 paper_build.md 引用。
数据全部来自 tools/ 下的账单与实测文档，不引入任何推算。
"""
from __future__ import annotations

import sys
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

ROOT = Path(__file__).resolve().parent.parent.parent
OUT = ROOT / "paper" / "media"

# 账单按日（tools/阿里云百炼账单_2026-11-01至11-11.xlsx 的"按日明细"）
DAILY = [
    ("11-01", 14.3106, 1760),
    ("11-02", 4.0029, 284),
    ("11-03", 4.5971, 332),
    ("11-04", 4.3682, 271),
    ("11-05", 5.5423, 408),
    ("11-06", 4.8215, 233),
    ("11-07", 5.9871, 257),
    ("11-08", 2.8058, 122),
    ("11-09", 1.4796, 89),
    ("11-10", 7.2440, 386),
    ("11-11", 1.6997, 89),
]

# 缓存实测 7 次（tools/cost_cache_measured_2026-11-11.md 第一节）
CACHE = [
    (1, 0.0, "冷启动"),
    (2, 40.4, "跨轮"),
    (3, 98.8, "工具轮"),
    (4, 40.3, "跨轮"),
    (5, 98.4, "工具轮"),
    (6, 98.3, "工具轮"),
    (7, 40.5, "跨轮"),
]

plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "DejaVu Sans"]
plt.rcParams["axes.unicode_minus"] = False


def fig_daily() -> None:
    labels = [d[0] for d in DAILY]
    vals = [d[1] for d in DAILY]
    colors = ["#c0392b" if v > 10 else "#4a7fb5" for v in vals]

    fig, ax = plt.subplots(figsize=(7.2, 3.6), dpi=200)
    bars = ax.bar(labels, vals, color=colors, width=0.62)
    for b, v in zip(bars, vals):
        ax.text(b.get_x() + b.get_width() / 2, v + 0.18, "%.2f" % v,
                ha="center", va="bottom", fontsize=8.5)

    rest = vals[1:]
    mean_rest = sum(rest) / len(rest)
    ax.axhline(mean_rest, color="#e67e22", linestyle="--", linewidth=1.2)
    ax.text(len(vals) - 0.5, mean_rest + 0.35,
            "剔除 11-01 后日均 %.2f 元" % mean_rest,
            ha="right", va="bottom", fontsize=9, color="#e67e22")

    ax.set_ylabel("当日消耗（元）")
    ax.set_ylim(0, 16.5)
    # 图号与标题由 paper_build.md 的图注提供，图内不重复画，
    # 否则 PDF 里会出现"图内标题 + 图注标题"两份。
    ax.annotate("1760 笔，占总额 25.2%\n（导入与批量实验）",
                xy=(0, 14.3106), xytext=(0.9, 12.2),
                fontsize=8, color="#c0392b",
                arrowprops=dict(arrowstyle="->", color="#c0392b", lw=1))
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    fig.tight_layout()
    fig.savefig(OUT / "fig_cost_daily.png", bbox_inches="tight")
    plt.close(fig)
    print("写出 paper/media/fig_cost_daily.png")


def fig_cache() -> None:
    idx = [c[0] for c in CACHE]
    rates = [c[1] for c in CACHE]
    kinds = [c[2] for c in CACHE]
    color_map = {"冷启动": "#95a5a6", "跨轮": "#4a7fb5", "工具轮": "#27ae60"}
    colors = [color_map[k] for k in kinds]

    fig, ax = plt.subplots(figsize=(7.2, 3.4), dpi=200)
    bars = ax.bar([str(i) for i in idx], rates, color=colors, width=0.62)
    for b, v, k in zip(bars, rates, kinds):
        ax.text(b.get_x() + b.get_width() / 2, v + 2, "%.1f%%" % v,
                ha="center", va="bottom", fontsize=8.5)

    ax.axhline(47.6, color="#8e44ad", linestyle=":", linewidth=1.3)
    ax.text(0.6, 51, "综合等效 47.6%", ha="left", fontsize=9, color="#8e44ad")

    ax.set_ylabel("前缀缓存命中率（%）")
    ax.set_ylim(0, 128)
    ax.set_xlabel("连续调用序号（同一会话，7 次）")
    # 图号与标题由 paper_build.md 的图注提供，图内不重复画。

    handles = [plt.Rectangle((0, 0), 1, 1, color=color_map[k]) for k in ("冷启动", "跨轮", "工具轮")]
    ax.legend(handles, ["冷启动", "跨轮（历史位移）", "工具轮（前缀不动）"],
              fontsize=8.5, frameon=False, ncol=3,
              loc="upper center", bbox_to_anchor=(0.5, 1.0))
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    fig.tight_layout()
    fig.savefig(OUT / "fig_cache_hit.png", bbox_inches="tight")
    plt.close(fig)
    print("写出 paper/media/fig_cache_hit.png")


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    fig_daily()
    fig_cache()
    rest = [d[1] for d in DAILY[1:]]
    print("剔除首日日均 %.4f 元，月化(30d) %.2f 元"
          % (sum(rest) / len(rest), sum(rest) / len(rest) * 30))
    print("含首日日均 %.4f 元，月化(30d) %.2f 元"
          % (sum(d[1] for d in DAILY) / 11, sum(d[1] for d in DAILY) / 11 * 30))
    return 0


if __name__ == "__main__":
    sys.exit(main())
