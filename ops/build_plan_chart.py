"""画计划书的两张示意图：五层架构、四本账与看板。

只用 matplotlib 的矩形与文字，不依赖外部图片；中文标注由脚本给定，避免生成模型写错字。
输出：dev/plan_src/img/arch.png、dev/plan_src/img/ledger.png
"""

from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import font_manager
from matplotlib.patches import FancyArrowPatch, FancyBboxPatch

OUT = Path(__file__).resolve().parents[1] / "dev" / "plan_src" / "img"
OUT.mkdir(parents=True, exist_ok=True)

FONT = None
for name in ("Microsoft YaHei", "SimHei", "SimSun"):
    try:
        font_manager.findfont(font_manager.FontProperties(family=name), fallback_to_default=False)
        FONT = name
        break
    except Exception:
        continue
if FONT is None:
    raise SystemExit("没有可用的中文字体，停止生成以免出乱码")
plt.rcParams["font.sans-serif"] = [FONT]
plt.rcParams["axes.unicode_minus"] = False

ICE = "#4F7FD6"
CYAN = "#2FA89E"
WARN = "#D9843F"
GREY = "#7D8DB8"
INK = "#1F2A3A"
SUB = "#5A6B85"


def box(ax, x, y, w, h, text, fc="#F4F7FC", ec=ICE, fs=9.0, bold=False, tc=INK, lw=1.0):
    ax.add_patch(FancyBboxPatch((x, y), w, h,
                                boxstyle="round,pad=0.02,rounding_size=0.10",
                                linewidth=lw, edgecolor=ec, facecolor=fc, zorder=2))
    ax.text(x + w / 2, y + h / 2, text, ha="center", va="center", fontsize=fs,
            color=tc, zorder=3, fontweight="bold" if bold else "normal",
            linespacing=1.45)


def arrow(ax, x1, y1, x2, y2, color=GREY, style="-|>", lw=1.2, ls="-"):
    ax.add_patch(FancyArrowPatch((x1, y1), (x2, y2), arrowstyle=style,
                                 mutation_scale=10, linewidth=lw,
                                 color=color, linestyle=ls, zorder=4))


def arch():
    fig, ax = plt.subplots(figsize=(7.6, 4.6), dpi=210)
    ax.set_xlim(0, 10)
    ax.set_ylim(0, 6.0)
    ax.axis("off")

    # 左侧横切模块：六个竖排小块，说明"四端共用一份状态"
    cross = ["会话登记", "手机推送", "工具名单", "断线问候", "自主推进", "token 记账"]
    ax.text(0.92, 5.80, "横切模块", ha="center", va="center", fontsize=8.2,
            color=GREY, fontweight="bold")
    for i, t in enumerate(cross):
        y = 0.55 + (5 - i) * 0.87
        box(ax, 0.12, y, 1.62, 0.68, t, fc="#F0F3F9", ec=GREY, fs=7.8, lw=0.9)

    layers = [
        ("接入层  Adapter", "协议转换 · 去重 · 鉴权（QQ / 网页 / 手机 / 短信）", 4.95, ICE),
        ("行为与任务层  Policy & Task", "意图包与打分 · 任务状态机 · 课表与周次 · 动作执行", 3.92, ICE),
        ("动力学内核  Dynamics", "六维情绪 · 图谱记忆 · 承诺账簿 · 逐字档（无网络 IO，可离线重放）", 2.89, CYAN),
        ("守护层  Guard", "隐私四检 · 静默时段 · 上下文清洗（只否决，不改写）", 1.86, WARN),
        ("表达层  Expression", "语言模型 · 语音合成 · 翻唱 · 绘画与说说", 0.83, CYAN),
    ]
    for title, sub, y, c in layers:
        box(ax, 1.95, y, 6.05, 0.82, "", fc="#FBFCFE", ec=c, lw=1.1)
        ax.text(2.12, y + 0.53, title, ha="left", va="center", fontsize=9.4,
                color=c, fontweight="bold")
        ax.text(2.12, y + 0.24, sub, ha="left", va="center", fontsize=6.9, color=SUB)
        ax.plot([1.78, 1.92], [y + 0.41, y + 0.41], color=GREY, lw=0.9, ls=":", zorder=1)

    # 右侧：状态与四本账
    box(ax, 8.18, 2.89, 1.72, 2.88,
        "状态快照\n\n四本账\n判定\n念头\n决策\n审计",
        fc="#F0F3F9", ec=GREY, fs=7.8, lw=0.9)
    ax.text(9.04, 5.92, "唯一出口", ha="center", va="center", fontsize=8.2,
            color=GREY, fontweight="bold")
    for y in (5.28, 4.25, 3.22):
        ax.plot([8.0, 8.16], [y, y], color=CYAN, lw=1.0, zorder=1)

    for y in (4.95, 3.92, 2.89, 1.86):
        arrow(ax, 4.97, y - 0.03, 4.97, y - 0.16, color=ICE, lw=1.0)

    fig.tight_layout(pad=0.15)
    fig.savefig(OUT / "arch.png", facecolor="white")
    plt.close(fig)


def ledger():
    fig, ax = plt.subplots(figsize=(7.6, 2.7), dpi=210)
    ax.set_xlim(0, 10)
    ax.set_ylim(0.55, 4.42)
    ax.axis("off")

    rows = [
        ("开火判定账\nfire_eval\n每次评估的五种结局", 0.10, 2.55, ICE),
        ("念头账\nthought_trace\n每次生成的输入与输出", 0.10, 0.85, ICE),
    ]
    for text, x, y, c in rows:
        box(ax, x, y, 1.85, 1.35, text, fc="#F4F7FC", ec=c, fs=7.8)

    box(ax, 2.20, 2.10, 1.85, 1.80, "决策账\ndecisions\n意图 · 打分\n说出或沉默", fc="#F4F7FC", ec=CYAN, fs=7.8)
    box(ax, 4.30, 2.10, 1.60, 1.80, "统一出口\nemit()\n一次外发\n同时写两本账", fc="#EAF1FD", ec=ICE, fs=7.8, bold=True)
    box(ax, 6.15, 2.10, 1.62, 1.80, "审计账\nshihai_audit\n真正外发的\n动作与文本", fc="#F4F7FC", ec=CYAN, fs=7.8)
    box(ax, 8.02, 0.85, 1.88, 3.05,
        "客户端看板\n七张图\n\n念头流\n开口漏斗\n日常格栅\n题材热力\nSNF 双栏\n三本账对账\nQ 表与隐私闸",
        fc="#F7FBF8", ec=CYAN, fs=7.4)

    arrow(ax, 1.97, 3.25, 2.18, 3.25, color=ICE)
    arrow(ax, 1.97, 1.52, 2.18, 2.55, color=ICE)
    arrow(ax, 4.07, 3.00, 4.28, 3.00, color=ICE)
    arrow(ax, 5.92, 3.00, 6.13, 3.00, color=CYAN)
    arrow(ax, 7.79, 3.00, 8.00, 3.00, color=CYAN, lw=1.4)

    ax.text(0.10, 4.24, "评估 → 决定 → 生成 → 外发，每一步都留账；看板只读账本，不改账本",
            ha="left", va="center", fontsize=7.8, color=SUB)

    fig.tight_layout(pad=0.15)
    fig.savefig(OUT / "ledger.png", facecolor="white")
    plt.close(fig)


if __name__ == "__main__":
    arch()
    ledger()
    for name in ("arch.png", "ledger.png"):
        p = OUT / name
        print(name, p.exists(), p.stat().st_size if p.exists() else 0)
