# -*- coding: utf-8 -*-
"""读 astrbot.log 里的 [cache-diag] / [recall-diag]，给出可判定的结论。

设计前提（2026-11-13 实测定位后确立）：
  1. 命中率掉到 ~1.8k（只剩固定前缀）的那些轮，与"是否重启"无必然关系，
     而与"这一轮是否改写了历史"（长文档瘦身 / 窗口裁剪 / 打断补录）有关。
     所以判据不是"重启了几次"，而是 ctxh 是否等于 ctxprev。
  2. seq=1 必为冷启动，缓存必然为 0，一律剔除；否则它会污染均值。
  3. 金额只认账单，本脚本只输出结构指标（token 规模、命中率、recall 使用率），
     不折算成钱。

用法：
  python scripts/analyze_cache_diag.py                # 全量
  python scripts/analyze_cache_diag.py 2026-11-13     # 指定日期
  python scripts/analyze_cache_diag.py 2026-11-13 --raw   # 逐条打印
"""
from __future__ import annotations

import re
import sys
from collections import Counter, defaultdict

LOG = r"data\logs\astrbot.log"

# 新格式（带生命周期标记）
NEW = re.compile(
    r"\[(\d{4}-\d{2}-\d{2} [0-9:]{8})\].*?\[cache-diag\]"
    r" boot=(\S+) seq=(\S+) ctxh=(\S+) ctxprev=(\S+) ctx_msgs=(\S+)"
    r" in_other=(\d+) in_cached=(\d+) out=(\d+) hit=([0-9.]+)%"
)
# 旧格式（升级前的历史数据，只能整体统计，无法判断前缀是否断裂）
OLD = re.compile(
    r"\[(\d{4}-\d{2}-\d{2} [0-9:]{8})\].*?\[cache-diag\]"
    r" in_other=(\d+) in_cached=(\d+) out=(\d+) hit=([0-9.]+)%"
)
RECALL = re.compile(
    r"\[(\d{4}-\d{2}-\d{2} [0-9:]{8})\].*?\[recall-diag\]"
    r" kw=(\S+) days=(\S+) role=(\S+) owner=(\S+) hit=(\d+)"
)


def mean(xs):
    return sum(xs) / len(xs) if xs else 0.0


def pct(a, b):
    return (a / b * 100.0) if b else 0.0


def main():
    date_filter = None
    raw = False
    for a in sys.argv[1:]:
        if a == "--raw":
            raw = True
        elif re.match(r"\d{4}-\d{2}-\d{2}", a):
            date_filter = a

    text = open(LOG, encoding="utf-8", errors="replace").read()
    rows_new = []
    rows_old = []
    for line in text.splitlines():
        m = NEW.search(line)
        if m:
            rows_new.append(dict(
                ts=m.group(1), boot=m.group(2), seq=m.group(3),
                ctxh=m.group(4), ctxprev=m.group(5), ctx_msgs=m.group(6),
                io=int(m.group(7)), ic=int(m.group(8)), ou=int(m.group(9)),
                hit=float(m.group(10)),
            ))
            continue
        o = OLD.search(line)
        if o:
            rows_old.append(dict(
                ts=o.group(1), io=int(o.group(2)), ic=int(o.group(3)),
                ou=int(o.group(4)), hit=float(o.group(5)),
            ))

    if date_filter:
        rows_new = [r for r in rows_new if r["ts"].startswith(date_filter)]
        rows_old = [r for r in rows_old if r["ts"].startswith(date_filter)]

    recall = []
    for line in text.splitlines():
        m = RECALL.search(line)
        if m and (not date_filter or m.group(1).startswith(date_filter)):
            recall.append(dict(ts=m.group(1), kw=m.group(2),
                               hit=int(m.group(6))))

    print("=" * 74)
    print("范围：%s" % (date_filter or "全部"))
    print("新格式 %d 条 / 旧格式 %d 条 / recall-diag %d 条"
          % (len(rows_new), len(rows_old), len(recall)))
    print("=" * 74)

    if not rows_new:
        print("没有带生命周期标记的记录。")
        print("说明：埋点是在 2026-11-13 之后加的，历史行只有旧格式——")
        print("旧格式无法判断'前缀是否断裂'，只能整体看命中率（见下方旧格式统计）。")
        if rows_old:
            _report_old(rows_old)
        return

    # ---- 剔除冷启动 ----
    cold = [r for r in rows_new if r["seq"] == "1"]
    warm = [r for r in rows_new if r["seq"] != "1"]
    print("\n【一】冷启动剔除")
    print("  seq=1（必为冷启动，已剔除）：%d 条" % len(cold))
    print("  剩余可统计：%d 条" % len(warm))
    if cold:
        print("  冷启动命中率均值：%.1f%%（预期接近 0，作为埋点有效性校验）"
              % mean([r["hit"] for r in cold]))

    if not warm:
        print("\n没有可统计的暖启动记录。")
        return

    # ---- 按"前缀是否断裂"分组 ----
    broken = [r for r in warm if r["ctxh"] != r["ctxprev"]]
    intact = [r for r in warm if r["ctxh"] == r["ctxprev"]]

    print("\n【二】按前缀指纹分组（核心判据）")
    print("  %-22s %-8s %-14s %-10s" % ("分组", "条数", "输入均值", "命中率均值"))
    print("  %-22s %-8d %-14.0f %.1f%%" % (
        "前缀已变（ctxh≠prev）", len(broken), mean([r["io"] + r["ic"] for r in broken]),
        mean([r["hit"] for r in broken]))
    )
    print("  %-22s %-8d %-14.0f %.1f%%" % (
        "前缀未变（ctxh=prev）", len(intact), mean([r["io"] + r["ic"] for r in intact]),
        mean([r["hit"] for r in intact]))
    )
    print("\n  → 若两组差异显著，则'前缀断裂'是命中率的主因，与重启无关。")

    # ---- 固定前缀实测 ----
    lowc = [r["ic"] for r in warm if r["hit"] < 10 and r["ic"] > 0]
    print("\n【三】固定前缀规模")
    if lowc:
        c = Counter(lowc)
        print("  低命中轮里最常见的 in_cached 值：%s"
              % "，".join("%d（%d 次）" % (v, n) for v, n in c.most_common(3)))
        print("  这个值即 system prompt + 工具 schema 的大小；")
        print("  命中只剩它，说明历史一个字都没吃到。")

    # ---- 按进程分组 ----
    print("\n【四】按 boot 分组（同一进程内）")
    by_boot = defaultdict(list)
    for r in warm:
        by_boot[r["boot"]].append(r)
    print("  %-10s %-6s %-12s %-10s" % ("boot", "条数", "输入均值", "命中率"))
    for b, rs in sorted(by_boot.items(), key=lambda kv: -len(kv[1]))[:8]:
        print("  %-10s %-6d %-12.0f %.1f%%" % (
            b, len(rs), mean([r["io"] + r["ic"] for r in rs]),
            mean([r["hit"] for r in rs])))

    # ---- 逐条 ----
    if raw:
        print("\n【五】逐条")
        print("  %-9s %-8s %-4s %-9s %-9s %-7s %-7s %s" % (
            "time", "boot", "seq", "ctxh", "prev", "other", "cached", "hit"))
        for r in rows_new:
            flag = "" if r["ctxh"] == r["ctxprev"] else "  <断裂"
            print("  %-9s %-8s %-4s %-9s %-9s %-7d %-7d %.1f%%%s" % (
                r["ts"][11:], r["boot"][-4:], r["seq"], r["ctxh"],
                r["ctxprev"], r["io"], r["ic"], r["hit"], flag))

    # ---- recall 使用率 ----
    print("\n【五】方案 A 的使用率（recall_transcript）")
    if recall:
        hits = [r["hit"] for r in recall]
        print("  调用次数：%d，命中条数均值：%.1f，零结果次数：%d"
              % (len(recall), mean(hits), sum(1 for h in hits if h == 0)))
        print("  每 100 次 LLM 请求对应的 recall 调用数：%.1f"
              % pct(len(recall), len(warm)))
        print("  → 若接近 0，说明原文不进注入之后没人去取回，'记忆'实际失效。")
    else:
        print("  0 次调用。埋点刚加，需要真实使用一段才能有读数；")
        print("  但若长期为 0，就是'省了钱、丢了原话'的明确信号。")

    # ---- 结论 ----
    print("\n【六】现在能下什么结论")
    if len(warm) < 30:
        print("  样本 %d 条，不足 30——只够看结构，不足以报数。" % len(warm))
    print("  · 可报：固定前缀规模、前缀断裂与命中率的因果关系（结构事实）")
    print("  · 可报：recall 调用率（使用事实，不受重启影响）")
    print("  · 不可报：日均成本金额——只能读账单")
    print("  · 不可报：'方案 A 省了多少钱'——需要同一负载各跑 3 天且中间不改注入策略")


def _report_old(rows):
    print("\n旧格式统计（无生命周期标记，无法分组）")
    by_date = defaultdict(list)
    for r in rows:
        by_date[r["ts"][:10]].append(r)
    print("  %-12s %-6s %-12s %-10s" % ("日期", "条数", "输入均值", "命中率"))
    for d, rs in sorted(by_date.items()):
        print("  %-12s %-6d %-12.0f %.1f%%" % (
            d, len(rs), mean([r["io"] + r["ic"] for r in rs]),
            mean([r["hit"] for r in rs])))


if __name__ == "__main__":
    main()
