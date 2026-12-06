"""本地实测：每轮请求到底喂了多少 token，钱花在哪。

数据来源只有两处，都是插件自己打的只读诊断行：
  [diag]       请求前：sys_chars / ctx_msgs / ctx_chars / tool_n / tool_chars
  [cache-diag] 响应后：in_other / in_cached / out / hit  ← provider 真实 usage

用法：
  python tools\\_token_audit.py             # 最近 3 天
  python tools\\_token_audit.py --days 1
  python tools\\_token_audit.py --last 10   # 附带最近 10 轮明细

只输出数字与长度，不打印任何正文（隐私约束）。
"""

import argparse
import os
import re
import statistics as st
import time
from collections import defaultdict

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
LOGS = [os.path.join(ROOT, "data", "logs", "astrbot.log.1"),
        os.path.join(ROOT, "data", "logs", "astrbot.log")]
BILL = os.path.join(ROOT, "docs", "bills", "2026-11-21_百炼代金券流水.csv")

TS = re.compile(r"^\[(\d{4}-\d{2}-\d{2}) (\d{2}:\d{2}:\d{2})\]")
DIAG = {
    "boot": re.compile(r"boot=(\d+)"),
    "seq": re.compile(r"seq=(\d+)"),
    "sys_chars": re.compile(r"sys_chars=(\d+)"),
    "sys_cn": re.compile(r"sys_cn=(\d+)"),
    "ctx_msgs": re.compile(r"ctx_msgs=(\d+)"),
    "ctx_chars": re.compile(r"ctx_chars=(\d+)"),
    "ctx_cn": re.compile(r"ctx_cn=(\d+)"),
    "tool_n": re.compile(r"tool_n=(\d+)"),
    "tool_chars": re.compile(r"tool_chars=(\d+)"),
    "tool_cn": re.compile(r"tool_cn=(\d+)"),
    "tool_top": re.compile(r"tool_top=(\S*)"),
    "last_role": re.compile(r"last_role=(\w+)"),
    "sid_kind": re.compile(r"sid_kind=(\w+)"),
}
CACHE = {
    "boot": re.compile(r"boot=(\d+)"),
    "seq": re.compile(r"seq=(\d+)"),
    "in_other": re.compile(r"in_other=(\d+)"),
    "in_cached": re.compile(r"in_cached=(\d+)"),
    "out": re.compile(r"out=(\d+)"),
    "hit": re.compile(r"hit=(\d+\.\d+)"),
}


def grab(line, pats):
    out = {}
    for k, rx in pats.items():
        m = rx.search(line)
        if not m:
            return None
        out[k] = m.group(1)
    return out


def load(days):
    since = time.time() - days * 86400
    diags, caches = {}, {}
    for path in LOGS:
        if not os.path.exists(path):
            continue
        for line in open(path, encoding="utf-8", errors="ignore"):
            m = TS.match(line)
            if not m:
                continue
            try:
                t = time.mktime(time.strptime(m.group(1) + " " + m.group(2), "%Y-%m-%d %H:%M:%S"))
            except Exception:
                continue
            if t < since:
                continue
            if "[diag] ts=" in line:
                d = grab(line, DIAG)
                if d:
                    d["date"] = m.group(1)
                    diags[(d["boot"], d["seq"])] = d
            elif "[cache-diag]" in line:
                c = grab(line, CACHE)
                if c:
                    c["date"] = m.group(1)
                    caches[(c["boot"], c["seq"])] = c
    rows = []
    for key, c in caches.items():
        d = diags.get(key)
        if not d:
            continue
        io, ic, ou = int(c["in_other"]), int(c["in_cached"]), int(c["out"])
        rows.append({
            "date": c["date"],
            "prompt": io + ic,
            "in_other": io,
            "in_cached": ic,
            "out": ou,
            "hit": ic / (io + ic) if (io + ic) else 0.0,
            "sys_chars": int(d["sys_chars"]),
            "sys_cn": int(d["sys_cn"]),
            "ctx_chars": int(d["ctx_chars"]),
            "ctx_cn": int(d["ctx_cn"]),
            "tool_chars": int(d["tool_chars"]),
            "tool_cn": int(d["tool_cn"]),
            "tool_top": d.get("tool_top", ""),
            "ctx_msgs": int(d["ctx_msgs"]),
            "tool_n": int(d["tool_n"]),
            "sid_kind": d["sid_kind"],
            "last_role": d["last_role"],
        })
    return rows


def bills():
    """账单单数（每单＝一次计费请求）与实扣总额，用来校准单轮单价。"""
    if not os.path.exists(BILL):
        return None
    n, total = 0, 0.0
    for line in open(BILL, encoding="utf-8-sig", errors="ignore").read().splitlines()[1:]:
        parts = [p.strip() for p in line.split(",")]
        if len(parts) < 7:
            continue
        try:
            total += abs(float(parts[5]))
            n += 1
        except Exception:
            continue
    return n, total


def pct(rows, q):
    if not rows:
        return 0
    vals = sorted(r["prompt"] for r in rows)
    i = min(len(vals) - 1, max(0, int(round(q * (len(vals) - 1)))))
    return vals[i]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=float, default=3)
    ap.add_argument("--last", type=int, default=12)
    a = ap.parse_args()

    rows = load(a.days)
    if not rows:
        print("最近 %.1f 天没有成对的 diag / usage 记录。" % a.days)
        return

    by_date = defaultdict(list)
    for r in rows:
        by_date[r["date"]].append(r)

    print("=" * 78)
    print("一、真实口径：每轮请求的输入 / 输出 token（provider usage）")
    print("=" * 78)
    print("%-12s %6s %10s %10s %10s %8s %9s" %
          ("日期", "请求", "输入P50", "输入P90", "输入均值", "输出均值", "缓存命中"))
    for d in sorted(by_date):
        g = by_date[d]
        print("%-12s %6d %10d %10d %10.0f %8.0f %8.1f%%" % (
            d, len(g), pct(g, .5), pct(g, .9),
            st.mean([r["prompt"] for r in g]),
            st.mean([r["out"] for r in g]),
            st.mean([r["hit"] for r in g]) * 100))

    today = sorted(by_date)[-1]
    g = by_date[today]
    print("\n今天（%s）单轮输入：P50 %d / P90 %d token；其中未命中缓存 %d / 命中 %d"
          % (today, pct(g, .5), pct(g, .9),
             int(st.mean([r["in_other"] for r in g])),
             int(st.mean([r["in_cached"] for r in g]))))

    print("\n" + "=" * 78)
    print("二、输入构成：汉字/非汉字双系数回归（用真实 prompt_tokens 拟合）")
    print("=" * 78)
    # 假设 token ≈ a·汉字数 + b·非汉字字符数，用当天所有轮次的真实 usage 解最小二乘。
    S11 = S12 = S22 = T1 = T2 = 0.0
    for r in g:
        x1 = r["sys_cn"] + r["ctx_cn"] + r["tool_cn"]
        x2 = (r["sys_chars"] + r["ctx_chars"] + r["tool_chars"]) - x1
        y = r["prompt"]
        S11 += x1 * x1
        S12 += x1 * x2
        S22 += x2 * x2
        T1 += x1 * y
        T2 += x2 * y
    det = S11 * S22 - S12 * S12
    if det > 0:
        a_cn = (T1 * S22 - T2 * S12) / det
        b_asis = (T2 * S11 - T1 * S12) / det
    else:
        a_cn, b_asis = 0.65, 0.25
    print("拟合系数：汉字 %.3f token/字，非汉字 %.3f token/字符" % (a_cn, b_asis))

    def tok(chars, cn):
        return a_cn * cn + b_asis * (chars - cn)

    parts = [
        ("system prompt", st.mean([tok(r["sys_chars"], r["sys_cn"]) for r in g]), st.mean([r["sys_chars"] for r in g])),
        ("历史上下文", st.mean([tok(r["ctx_chars"], r["ctx_cn"]) for r in g]), st.mean([r["ctx_chars"] for r in g])),
        ("工具 schema", st.mean([tok(r["tool_chars"], r["tool_cn"]) for r in g]), st.mean([r["tool_chars"] for r in g])),
    ]
    tot = sum(p[1] for p in parts)
    for name, v, ch in parts:
        print("  %-16s %8.0f token  %5.1f%%   原始 %6.0f 字符" % (name, v, v / tot * 100 if tot else 0, ch))
    print("  三项合计 %.0f token（实测 prompt 均值 %.0f，差额为消息结构开销）"
          % (tot, st.mean([r["prompt"] for r in g])))
    print("  历史消息条数 P50 = %d" % st.median([r["ctx_msgs"] for r in g]))

    # 工具 schema 逐个长度：砍工具看这里
    tool_len = defaultdict(list)
    for r in g:
        for item in (r["tool_top"] or "").split(","):
            if ":" not in item:
                continue
            nm, ln = item.rsplit(":", 1)
            try:
                tool_len[nm].append(int(ln))
            except ValueError:
                continue
    if tool_len:
        print("\n  最胖的工具描述（字符数，按均值排序）：")
        for nm, lens in sorted(tool_len.items(), key=lambda kv: -st.mean(kv[1]))[:8]:
            print("    %-28s %6.0f 字符 ≈ %5.0f token" % (nm, st.mean(lens), tok(st.mean(lens), st.mean(lens) * 0.6)))

    print("\n" + "=" * 78)
    print("三、账单对照")
    print("=" * 78)
    b = bills()
    if b:
        n, total_cost = b
        print("  账单 %d 单，实扣 %.4f 元 → 平均 %.4f 元/单" % (n, total_cost, total_cost / n))
        print("  本窗口请求 %d 次（含工具续轮）" % len(rows))
    else:
        print("  没找到账单文件")

    print("\n" + "=" * 78)
    print("四、分型（决定该往哪省）")
    print("=" * 78)
    for key in ("sid_kind", "last_role"):
        agg = defaultdict(list)
        for r in rows:
            agg[r[key]].append(r["prompt"])
        for kk in sorted(agg):
            print("  %s=%-6s 次数 %4d  输入均值 %7.0f token"
                  % (key, kk, len(agg[kk]), st.mean(agg[kk])))

    print("\n" + "=" * 78)
    print("五、最近 %d 轮明细（只列数字）" % a.last)
    print("=" * 78)
    print("%-11s %10s %8s %7s %6s %8s %6s" %
          ("时间", "输入", "未命中", "命中", "输出", "历史字符", "条数"))
    for r in rows[-a.last:]:
        print("%-11s %10d %8d %7d %6d %8d %6d" % (
            r["date"][5:], r["prompt"], r["in_other"], r["in_cached"],
            r["out"], r["ctx_chars"], r["ctx_msgs"]))


if __name__ == "__main__":
    main()
