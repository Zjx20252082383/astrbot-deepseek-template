# -*- coding: utf-8 -*-
"""按时间窗对比「工具集是否逐轮抖动」——粘滞机制生效前后各跑一次。

为什么要这个指标：
  动态检索把工具 schema 换成每轮一变，看起来省了 2.5k 字符，但 schema 排在
  messages 之前，工具集一变，后面整段历史前缀缓存全部作废（历史均值 18k
  token）。所以真正的判据不是「集合多小」，而是「相邻两轮是否完全相同」。

用法：
  python scripts/token_budget/measure_toolset_churn.py                     # 全日志
  python scripts/token_budget/measure_toolset_churn.py 2026-11-15 17:03    # 从该时间起
"""
import re
import sys
from pathlib import Path

LOG = Path(__file__).resolve().parents[2] / "data" / "logs" / "astrbot.log"
PAT = re.compile(
    r"^\[(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)\].*?\[toolrag-shadow\] 动态将保留 (\d+) 个；"
    r"静态保留 \d+ 个；动态独有=([^\s\]]{0,400})")


def main():
    since = " ".join(sys.argv[1:3]) if len(sys.argv) >= 3 else ""
    rows = []
    for line in LOG.read_text(encoding="utf-8", errors="replace").splitlines():
        m = PAT.search(line)
        if m and (not since or m.group(1) >= since):
            rows.append(set(x for x in m.group(3).split(",") if x))
    print("样本轮数:", len(rows), ("（自 %s 起）" % since) if since else "（全日志）")
    if len(rows) < 2:
        print("样本不足：至少需要 2 个带 [toolrag-shadow] 的请求")
        return
    js = []
    for a, b in zip(rows, rows[1:]):
        u = a | b
        js.append(len(a & b) / len(u) if u else 1.0)
    js.sort()
    same = sum(1 for a, b in zip(rows, rows[1:]) if a == b)
    print("相邻轮 Jaccard: mean=%.3f  p50=%.3f  min=%.3f"
          % (sum(js) / len(js), js[len(js) // 2], js[0]))
    print("完全相同（前缀一个字节都没变、缓存必然命中）: %.1f%%（%d/%d）"
          % (100 * same / (len(rows) - 1), same, len(rows) - 1))
    print("集合大小 mean=%.1f  min=%d  max=%d"
          % (sum(len(r) for r in rows) / len(rows),
             min(len(r) for r in rows), max(len(r) for r in rows)))


if __name__ == "__main__":
    main()
