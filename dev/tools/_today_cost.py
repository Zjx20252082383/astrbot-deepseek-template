# -*- coding: utf-8 -*-
"""统计指定日期的百炼花费。两种口径，别混着用：

1) --bill <账单.csv>：直接读阿里云账单流水（代金券抵扣明细）。这是唯一准的口径。
   一次请求会拆成 2-3 条（输入未命中 / 输入命中 / 输出 分别计费），
   所以"条数"不是"请求数"，只按"处理金额"绝对值求和。

2) 默认（无 --bill）：读 astrbot.log 的 [cache-diag] 估。
   只覆盖主对话那一条链路，不含后台固结打分、qwen-vl 识图、语音合成，
   所以永远比账单少一截；单价写错还会再偏一次。只用来看趋势和单笔相对大小。

2026-11-21 校准记录：
    日志估 0.2561 元（按宣传价 1/0.02/4 再叠周末半价）
    账单实扣 0.9597 元（145 条，02:19:41 -> 10:47:44）
    差 3.7 倍。峰值三笔都在 10 点：10:25 0.1207、10:41 0.1431、10:42 0.2123，
    合计 0.4761，就是"发布/确认"那串多轮工具调用。
    由此把默认单价改成账单反推档 4 / 0.16 / 16。

用法：
    python tools\_today_cost.py 2026-11-21 --bill docs\bills\2026-11-21_百炼代金券流水.csv
    python tools\_today_cost.py 2026-11-21              # 日志估，账单反推单价
    python tools\_today_cost.py 2026-11-21 --promo      # 日志估，宣传价（忙闲分开）
"""
import csv
import io
import re
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LOG = ROOT / "data" / "logs" / "astrbot.log"

# 宣传价（元/百万 token），22:00-08:00 闲时 / 其余忙时
PRICE_PROMO = {
    "idle": {"miss": 1.00, "hit": 0.02, "out": 4.00},
    "busy": {"miss": 2.00, "hit": 0.04, "out": 8.00},
}
# 账单反推档（2026-11-21 校准，不分忙闲）
PRICE_BILL = {"miss": 4.00, "hit": 0.16, "out": 16.00}


def report_bill(path):
    rows = list(csv.DictReader(io.open(str(path), encoding="utf-8-sig")))
    if not rows:
        print("账单是空的")
        return 1

    def amount(r):
        raw = (r.get("处理金额") or r.get("处理金额 ") or "").strip()
        try:
            return abs(float(raw))
        except ValueError:
            return 0.0

    total = sum(amount(r) for r in rows)
    times = [r["处理时间"].strip() for r in rows if r.get("处理时间")]
    by_hour, by_hour_n = defaultdict(float), defaultdict(int)
    by_min, by_min_n = defaultdict(float), defaultdict(int)
    for r in rows:
        t = (r.get("处理时间") or "").strip()
        if len(t) < 16:
            continue
        by_hour[t[11:13]] += amount(r)
        by_hour_n[t[11:13]] += 1
        by_min[t[:16]] += amount(r)
        by_min_n[t[:16]] += 1

    print("账单流水  %s" % path.name)
    print("明细条数  %d（一次请求拆 2-3 条，不是请求数）" % len(rows))
    if times:
        print("时间范围  %s -> %s" % (min(times), max(times)))
    print("实扣金额  %.4f 元" % total)
    print()
    print("按小时：")
    peak = max(by_hour.values()) if by_hour else 1
    for h in sorted(by_hour):
        bar = "#" * int(round(by_hour[h] / peak * 40))
        print("  %s 时 %8.4f 元 (%3d 条) %s" % (h, by_hour[h], by_hour_n[h], bar))
    print()
    print("最贵 5 分钟：")
    for m, v in sorted(by_min.items(), key=lambda kv: -kv[1])[:5]:
        print("  %s  %.4f 元  %d 条" % (m, v, by_min_n[m]))
    return 0


def report_log(day, promo, half):
    re_line = re.compile(
        r"\[(\d{4}-\d{2}-\d{2}) (\d{2}):(\d{2}):(\d{2})\].*\[cache-diag\].*?"
        r"seq=(\d+).*?in_other=(\d+) in_cached=(\d+) out=(\d+) hit=(\S+)"
    )
    rows = []
    with io.open(LOG, "r", encoding="utf-8", errors="replace") as f:
        for line in f:
            if "[cache-diag]" not in line:
                continue
            m = re_line.search(line)
            if not m:
                continue
            d, h, mi, s, seq, miss, hit, out, hr = m.groups()
            if d != day:
                continue
            h = int(h)
            if promo:
                band = "idle" if (half or not (8 <= h < 22)) else "busy"
                price = PRICE_PROMO[band]
            else:
                band = "bill"
                price = PRICE_BILL
            rows.append(dict(t="%02d:%s:%s" % (h, mi, s), seq=int(seq), miss=int(miss),
                             hit=int(hit), out=int(out), band=band, price=price))

    tot = dict(miss=0, hit=0, out=0, cost=0.0)
    for r in rows:
        p = r["price"]
        c = (r["miss"] * p["miss"] + r["hit"] * p["hit"] + r["out"] * p["out"]) / 1e6
        r["cost"] = c
        tot["miss"] += r["miss"]; tot["hit"] += r["hit"]; tot["out"] += r["out"]; tot["cost"] += c

    label = "宣传价（忙闲分开）" if promo else "账单反推档 4/0.16/16"
    print("日期 %s  日志口径 = %s" % (day, label))
    print("请求数 %d（只含主对话，不含后台打分/识图/语音）" % len(rows))
    print("输入未命中 {:,}  token".format(tot["miss"]))
    print("输入命中   {:,}  token".format(tot["hit"]))
    print("输出       {:,}  token".format(tot["out"]))
    inp = tot["miss"] + tot["hit"]
    print("命中率     %.1f%%" % (tot["hit"] / inp * 100) if inp else "命中率 n/a")
    print("合计估算   %.4f 元" % tot["cost"])
    print()
    print("时间   band  seq  miss   hit    out   hit%   元")
    for r in rows:
        inp_ = r["miss"] + r["hit"]
        print("%s %4s %3d %6d %6d %5d %5.1f%% %.4f" % (
            r["t"], r["band"], r["seq"], r["miss"], r["hit"], r["out"],
            (r["hit"] / inp_ * 100 if inp_ else 0), r["cost"]))
    if rows:
        top = sorted(rows, key=lambda r: -r["cost"])[:3]
        print()
        print("最贵 3 笔：" + "、".join("%s %.4f" % (r["t"], r["cost"]) for r in top))
    print()
    print("提示：要跟钱包对上，用 --bill 读账单 CSV；这个数只当趋势看。")
    return 0


def main():
    args = sys.argv[1:]
    bill = ""
    if "--bill" in args:
        i = args.index("--bill")
        bill = args[i + 1] if i + 1 < len(args) else ""
        args = args[:i] + args[i + 2:]
    day = args[0] if args and not args[0].startswith("--") else datetime.now().strftime("%Y-%m-%d")
    if bill:
        p = Path(bill)
        if not p.is_absolute():
            p = ROOT / p
        if not p.exists():
            print("账单文件不存在：%s" % p)
            return 1
        return report_bill(p)
    return report_log(day, promo="--promo" in args, half="--half" in args)


if __name__ == "__main__":
    sys.exit(main())
