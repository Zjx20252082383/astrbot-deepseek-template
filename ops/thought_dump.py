# -*- coding: utf-8 -*-
"""把 thought_trace.jsonl 摆成"每次念头一行"的对账表。

日志里有两类行，靠 tid 配对：
  kind=llm      给了什么（system 全文 + prompt）、吐出什么、第几遍、耗时
  kind=outcome  后来怎么了（dup_rewrite / privacy_gate / privacy_pass / final）

用法（仓库根目录）：
  python ops\\thought_dump.py                    只看摘要，最近 30 条
  python ops\\thought_dump.py --n 100 --action post_feed
  python ops\\thought_dump.py --full             连 system 正文一起导出成 md
"""
from __future__ import annotations

import json
import os
import sys

sys.stdout.reconfigure(encoding="utf-8")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TRACE = os.path.join(ROOT, "data", "plugin_data", "shihai", "thought_trace.jsonl")

OUTCOME_CN = {
    "dup_rewrite": "反重复打回，重写",
    "privacy_gate": "隐私闸拦下",
    "privacy_pass": "过隐私闸",
    "final": "",
}


def load(path: str) -> list[dict]:
    rows = []
    if not os.path.exists(path):
        return rows
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except Exception:
                continue
    return rows


def main() -> int:
    argv = sys.argv[1:]
    n = 30
    want = ""
    full = "--full" in argv
    for i, a in enumerate(argv):
        if a == "--n" and i + 1 < len(argv):
            n = int(argv[i + 1])
        if a == "--action" and i + 1 < len(argv):
            want = argv[i + 1]

    if not os.path.exists(TRACE):
        print(f"还没有念头账本：{TRACE}")
        print("（重启 AstrBot 之后，第一次生成就会创建它）")
        return 0

    rows = load(TRACE)
    llm = [r for r in rows if r.get("kind") == "llm"]
    if want:
        llm = [r for r in llm if r.get("action") == want]
    by_tid: dict[str, list[dict]] = {}
    for r in rows:
        if r.get("kind") == "outcome":
            by_tid.setdefault(r.get("tid", ""), []).append(r)

    print(f"念头总数 {len(llm)}，账本行 {len(rows)}，展示最近 {min(n, len(llm))} 条")
    for r in llm[-n:]:
        outs = by_tid.get(r.get("tid", ""), [])
        fate = "；".join(
            (OUTCOME_CN.get(o.get("stage", ""), o.get("stage", ""))
             + (f"（{o.get('outcome') or o.get('reason') or ''}）"
                if (o.get("outcome") or o.get("reason")) else ""))
            for o in outs) or "无后续"
        print("-" * 78)
        print(f"[{r.get('t')}] {r.get('tid')}  {r.get('caller')} / {r.get('action')}"
              f"  第{r.get('attempt')}遍  {r.get('dur_ms')}ms  out={r.get('output_n')}字")
        print(f"  结局：{fate}")
        if r.get("err"):
            print(f"  异常：{r['err']}")
        out = str(r.get("output", "")).replace("\n", " ")
        print(f"  吐出：{out[:160]}")
        if full:
            print("  ---- system ----")
            print(str(r.get("system", "")))
            print("  ---- prompt ----")
            print(str(r.get("prompt", "")))
            print("  ---- 结局明细 ----")
            for o in outs:
                print("   " + json.dumps(o, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
