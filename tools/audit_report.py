"""审计报告：读 shihai_audit.jsonl，出四组行为审查里可离线计算的部分。

用法：
    python audit_report.py                # 全部数据
    python audit_report.py --since 1h     # 只看最近 1 小时
    python audit_report.py --samples 20   # 每档抽 20 条给人标

覆盖的指标（其余需要在线实验，脚本不假装能算）：
  三-1 触发归因率      proactive 行里 reason 非空占比
  二-3 锚点重复率      同 action 文本的 3-gram Jaccard 最大值
  二-1 幻觉率（代理）   text 是否用到了当轮注入的记忆条目（memo 命中率）
  一-1 档位混淆率      抽样导出：(e.level, text) 配对，供人工/小模型盲标
  一-2 情绪惯性        相邻两轮 e.level 变化幅度（需连续多轮才有意义）
"""

from __future__ import annotations

import io
import json
import os
import re
import sys
import time
from collections import Counter, defaultdict

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

PD = r"E:\Users\zjx\Desktop\deepseek接QQ小号\data\plugin_data\shihai"
AUDIT = os.path.join(PD, "shihai_audit.jsonl")

CJK = re.compile(r"[^\u4e00-\u9fffA-Za-z0-9]")


def load(since_sec: float = 0.0):
    if not os.path.exists(AUDIT):
        print(f"没有审计文件：{AUDIT}")
        print("（这份文件由重启后的每一轮自动追加；未重启就不会有内容）")
        return []
    rows = []
    for ln in open(AUDIT, encoding="utf-8"):
        ln = ln.strip()
        if not ln:
            continue
        try:
            r = json.loads(ln)
        except Exception:
            continue
        if float(r.get("ts", 0)) >= since_sec:
            rows.append(r)
    return rows


def ngrams(s: str, n: int = 3) -> set:
    s = CJK.sub("", s or "")
    return set(s[i:i + n] for i in range(len(s) - n + 1))


def jaccard(a: str, b: str) -> float:
    A, B = ngrams(a), ngrams(b)
    if not A or not B:
        return 0.0
    return len(A & B) / len(A | B)


def main() -> int:
    since = 0.0
    if "--since" in sys.argv:
        v = sys.argv[sys.argv.index("--since") + 1]
        m = re.match(r"(\d+)([hmd])", v)
        if m:
            mul = {"h": 3600, "m": 60, "d": 86400}[m.group(2)]
            since = time.time() - int(m.group(1)) * mul
    samples = 10
    if "--samples" in sys.argv:
        samples = int(sys.argv[sys.argv.index("--samples") + 1])

    rows = load(since)
    if not rows:
        return 1

    print("=" * 62)
    print(f"审计报告  共 {len(rows)} 轮")
    print("=" * 62)

    paths = Counter(r.get("path") for r in rows)
    print(f"\n通道分布: {dict(paths)}")

    # 三-1 触发归因率
    pro = [r for r in rows if r.get("path") == "proactive"]
    with_reason = [r for r in pro if str(r.get("reason") or "").strip()]
    print(f"\n【三-1 触发归因率】")
    print(f"  主动开口 {len(pro)} 次，带 reason {len(with_reason)} 次 "
          f"-> {len(with_reason)/len(pro):.0%}" if pro else "  没有主动开口样本")
    for r in pro[-8:]:
        print(f"    {str(r.get('action')):18s} reason={(str(r.get('reason') or '(空)'))[:30]}")

    # 二-3 锚点重复率
    print(f"\n【二-3 锚点重复率】")
    by_act = defaultdict(list)
    for r in pro:
        by_act[str(r.get("action"))].append(str(r.get("text") or ""))
    if not by_act:
        print("  无样本")
    for a, tx in by_act.items():
        if len(tx) < 2:
            print(f"  {a}: {len(tx)} 条（不足 2 条）")
            continue
        worst, pair = 0.0, None
        for i in range(len(tx)):
            for j in range(i + 1, len(tx)):
                s = jaccard(tx[i], tx[j])
                if s > worst:
                    worst, pair = s, (tx[i], tx[j])
        flag = "  <-- 高，需换由头" if worst >= 0.30 else ""
        print(f"  {a}: {len(tx)} 条，最高 3-gram Jaccard {worst:.2f}{flag}")

    # 二-1 幻觉率（代理）
    print(f"\n【二-1 记忆使用率（幻觉率的另一面）】")
    used = total = 0
    for r in rows:
        memo = r.get("memo") or []
        if not memo:
            continue
        total += 1
        txt = str(r.get("text") or "")
        hit = False
        for m in memo:
            c = str(m.get("c") or "")
            core = CJK.sub("", c)[:8]
            if core and core in CJK.sub("", txt):
                hit = True
                break
        if hit:
            used += 1
    if total:
        print(f"  注入过记忆的轮次 {total}，文本里真的用上 {used} -> {used/total:.0%}")
        print("  说明：这条只证明'她用了注入的记忆'，不能证明'她没编'。")
        print("        后半句需要 (text, memo) 配对逐条人工核，配对已在文件里。")
    else:
        print("  没有注入记忆的轮次")

    # 一-1 档位配对抽样
    print(f"\n【一-1 档位混淆率】抽样配对（每档最多 {samples} 条，供盲标）")
    by_level = defaultdict(list)
    for r in rows:
        lv = str((r.get("e") or {}).get("level") or "")
        if lv and r.get("text"):
            by_level[lv].append(r)
    for lv in ("平静", "微起", "明显", "强烈"):
        bucket = by_level.get(lv) or []
        if not bucket:
            continue
        print(f"\n  --- {lv}（{len(bucket)} 条）---")
        for r in bucket[:samples]:
            t = str(r.get("text") or "").replace("\n", " ")
            print(f"    [{str(r.get('path'))[:4]}] {t[:60]}")

    # 一-2 情绪惯性
    print(f"\n【一-2 情绪惯性】相邻两轮档位变化")
    seq = [str((r.get("e") or {}).get("level") or "") for r in rows if (r.get("e") or {}).get("level")]
    order = ["平静", "微起", "明显", "强烈"]
    if len(seq) >= 2:
        jumps = 0
        for a, b in zip(seq, seq[1:]):
            if a in order and b in order and abs(order.index(a) - order.index(b)) >= 2:
                jumps += 1
        print(f"  轮次 {len(seq)}，跨两档以上跳变 {jumps} 次")
        print("  逐轮:", " -> ".join(seq[-12:]))
        print("  说明：跨档跳变只说明状态在动；'文本是否跟着动'要看上面的配对。")
    else:
        print("  不足两轮")

    return 0


if __name__ == "__main__":
    sys.exit(main())
