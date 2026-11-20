# -*- coding: utf-8 -*-
"""§5 shadow 对照：算「真实漏召率」。

口径（严格按文档 §5，不用 meta-tool 兜底）：
  从 [toolrag-sample]（每 10 次请求抽 1 次的动态 keep 集）出发，向后把本轮
  runner 真实打印的 `使用工具：X` 归属到该样本；只要 X 不在样本 keep 集里，
  记一次真实漏召。

  · 分母 = 样本覆盖到的真实工具调用次数（不是请求数）
  · 分子 = 其中动态 top-k(+同族+常驻) 没给出的次数
  样本之间用 [diag] 切分（每个请求开头会打一条 diag），工具调用只能归属到
  它前面最近的那个样本。

用法：python scripts/token_budget/eval_shadow_recall.py
需要日志里存在 [toolrag-sample] 行（shadow 模式下每 10 次请求落一条）。
"""
from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LOG = ROOT / "data" / "logs" / "astrbot.log"

SAMPLE = re.compile(r"\[toolrag-sample\] seq=(\d+) sid=(\S+) keep_n=(\d+) keep=\[([^\]]*)\]")
CALL = re.compile(r"使用工具：([a-zA-Z0-9_\-\u4e00-\u9fff]+)，参数")


def main() -> None:
    lines = LOG.read_text(encoding="utf-8", errors="replace").splitlines()
    samples = 0
    cur_keep: set[str] | None = None
    used: Counter = Counter()
    missed: Counter = Counter()
    sample_uses = 0

    for line in lines:
        if "[diag]" in line:
            cur_keep = None            # 新请求开始，旧样本不再归属
            continue
        m = SAMPLE.search(line)
        if m:
            samples += 1
            cur_keep = set(x for x in m.group(4).split(",") if x)
            continue
        m = CALL.search(line)
        if m and cur_keep is not None:
            name = m.group(1)
            used[name] += 1
            sample_uses += 1
            if name not in cur_keep:
                missed[name] += 1

    print(f"抽样样本数 = {samples}")
    if not sample_uses:
        print("样本下没有可归属的真实工具调用（日志还没积累到，或没触发抽样）。")
        print("说明：需重启后按 shadow 模式跑一段时间，日志里出现 [toolrag-sample] 才有数。")
        return

    print(f"样本覆盖的真实工具调用 = {sample_uses} 次")
    print(f"真实漏召 = {sum(missed.values())} 次 → 漏召率 {sum(missed.values())/sample_uses*100:.1f}%")
    if missed:
        print("漏召明细：")
        for n, c in missed.most_common():
            print(f"  {n:26} {c}")
    print("\n实际被调用过的工具（样本内）：")
    for n, c in used.most_common(15):
        print(f"  {n:26} {c}")


if __name__ == "__main__":
    main()
