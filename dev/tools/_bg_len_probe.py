# -*- coding: utf-8 -*-
"""后台链路输出长度探针（2026-11-20，鑫鑫定）。

背景：关掉深度思考后，省的是 reasoning（占输出 81%），正文本身长度应该差不多。
如果某条链路的正文突然塌到个位数，那才是"模型偷懒"——这种退化在账单上完全
看不出来（token 反而更少、更便宜），只能靠长度分布发现。

数据来源：
    插件在每条后台链路的模型调用后打一行 ``[bg-len] <tag> chars=<n>``
    （见 modules/provider_pick.py::log_len），日志在 data/logs/astrbot.log。

基线对照（"带思考"时期产生的真实产出，不靠回忆）：
    douyin-patrol  ← data/douyin_media/replied_comments.json 里已发出的回复
    post           ← data/douyin_media/.last_post.json 的 caption
    douyin-watch / memory-consolidate ← 无历史存量，等重启后自己积累，先只看形态

用法：
    python tools/_bg_len_probe.py                 # 全量日志
    python tools/_bg_len_probe.py --tail 2000     # 只看最后 2000 行
    python tools/_bg_len_probe.py --since 2026-11-20
"""
from __future__ import annotations

import argparse
import io
import json
import os
import re
import statistics
import sys
from collections import defaultdict
from pathlib import Path

PROJ = Path(__file__).resolve().parents[2]
LOG = PROJ / "data" / "logs" / "astrbot.log"
REPLIED = PROJ / "data" / "douyin_media" / "replied_comments.json"
LAST_POST = PROJ / "data" / "douyin_media" / ".last_post.json"

LEN_RE = re.compile(r"\[bg-len\]\s+([\w\-]+)\s+chars=(\d+)")
PROV_RE = re.compile(r"\[bg-provider\]\s+(\S+)\s+实际模型=([^\s（]+)")

# 长度跌到基线的这个比例以下就报警。0.7 是拍的：正常波动（风格、话题）
# 到不了三成跌幅，跌到七成以下基本就是"没内容了"。
DROP_RATIO = 0.70

# 这些链路的 0 字是**合法输出**，不是退化：douyin-watch 的 text 字段为空
# 意味着模型选了 "act":"none"（什么都不做，本来就是大多数情况）。
# 把它们算进中位数会让基线钉在 0，之后永远误报"塌陷"。
ALLOW_ZERO = {"douyin-watch"}


def load_baselines() -> dict[str, float]:
    """从历史真实产出算基线中位数。拿不到就跳过，不编数。"""
    base: dict[str, float] = {}
    if REPLIED.exists():
        try:
            rows = json.loads(io.open(REPLIED, encoding="utf-8").read())
            vals = [len(str(r.get("reply") or "")) for r in rows if str(r.get("reply") or "").strip()]
            if vals:
                base["douyin-patrol"] = statistics.median(vals)
                print(f"[基线] douyin-patrol 中位数 {base['douyin-patrol']:.0f} 字（历史 {len(vals)} 条）")
        except Exception as exc:  # noqa: BLE001
            print(f"[基线] 读回评论历史失败: {exc}")
    if LAST_POST.exists():
        try:
            d = json.loads(io.open(LAST_POST, encoding="utf-8").read())
            cap = str(d.get("caption") or "")
            if cap:
                base["post"] = float(len(cap))
                print(f"[基线] post 中位数 {base['post']:.0f} 字（最近一条说说）")
        except Exception as exc:  # noqa: BLE001
            print(f"[基线] 读最近说说失败: {exc}")
    return base


def parse_log(path: Path, tail: int | None, since: str | None):
    if not path.exists():
        print(f"[错误] 日志不存在: {path}")
        return None
    raw = io.open(path, encoding="utf-8", errors="replace").read().splitlines()
    if tail:
        raw = raw[-tail:]
    samples: dict[str, list[int]] = defaultdict(list)
    providers: dict[str, set[str]] = defaultdict(set)
    for line in raw:
        if since and since not in line[:32]:
            # 日志行首是时间戳；since 只做粗过滤，漏掉也不影响统计口径
            if not re.search(r"\d{4}-\d{2}-\d{2}", line[:32]):
                continue
        m = LEN_RE.search(line)
        if m:
            samples[m.group(1)].append(int(m.group(2)))
            continue
        m = PROV_RE.search(line)
        if m:
            providers[m.group(1)].add(m.group(2))
    return samples, providers


def report(samples: dict[str, list[int]], base: dict[str, float]) -> int:
    if not samples:
        print("\n[空] 日志里还没有 [bg-len] 行。重启 AstrBot 后各链路才会开始产出。")
        return 0
    print(f"\n{'链路':<26}{'条数':>5}{'均值':>7}{'中位':>7}{'最小':>6}{'最大':>6}{'末5均值':>9}  判定")
    print("-" * 78)
    warn = 0
    for tag, vals in sorted(samples.items()):
        zeros = sum(1 for v in vals if v == 0)
        # 允许为空的链路只拿非零样本算分布，0 单独计数
        stat_vals = [v for v in vals if v > 0] if tag in ALLOW_ZERO else vals
        if not stat_vals:
            print(f"{tag:<26}{len(vals):>5}{'-':>7}{'-':>7}{'-':>6}{'-':>6}{'-':>9}  "
                  f"全为空输出（{zeros} 条，多为 act=none）")
            continue
        n = len(stat_vals)
        mean = statistics.mean(stat_vals)
        med = statistics.median(stat_vals)
        mn, mx = min(stat_vals), max(stat_vals)
        last5 = statistics.mean(stat_vals[-5:])
        note = f"；另有 {zeros} 条空输出" if zeros else ""
        verdict = "-"
        if tag in base:
            ratio = last5 / base[tag] if base[tag] else 0
            if ratio < DROP_RATIO:
                verdict = f"⚠ 变短（{ratio:.0%} of {base[tag]:.0f}）{note}"
                warn += 1
            else:
                verdict = f"正常（{ratio:.0%} of {base[tag]:.0f}）{note}"
        elif n >= 5:
            # 没有历史基线时，用自身前半段做参照，只看"最近是否塌陷"
            half = stat_vals[: n // 2] or stat_vals
            ratio = last5 / statistics.mean(half) if statistics.mean(half) else 0
            verdict = (f"⚠ 自比塌陷（{ratio:.0%}）{note}" if ratio < DROP_RATIO
                       else f"自比正常（{ratio:.0%}）{note}")
            warn += 1 if ratio < DROP_RATIO else 0
        else:
            verdict = f"待积累（{n}/5）{note}"
        print(f"{tag:<26}{n:>5}{mean:>7.1f}{med:>7.1f}{mn:>6}{mx:>6}{last5:>9.1f}  {verdict}")
    print()
    return warn


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--file", default=str(LOG))
    ap.add_argument("--tail", type=int, default=0, help="只看最后 N 行（0=全量）")
    ap.add_argument("--since", default="", help="粗过滤起始日期，如 2026-11-20")
    a = ap.parse_args()

    base = load_baselines()
    parsed = parse_log(Path(a.file), a.tail or None, a.since or None)
    if parsed is None:
        return 2
    samples, providers = parsed

    warn = report(samples, base)

    if providers:
        print("实际生效的模型（来自 [bg-provider]）：")
        for tag, ids in sorted(providers.items()):
            print(f"  {tag:<22} {' / '.join(sorted(ids))}")
    else:
        print("\n[提示] 没有 [bg-provider] 行：日志可能还没重启，或这几条链路还没跑过。")

    if warn:
        print(f"\n⚠ {warn} 条链路疑似变短，去看对应的真实产出再决定要不要回滚 provider。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
