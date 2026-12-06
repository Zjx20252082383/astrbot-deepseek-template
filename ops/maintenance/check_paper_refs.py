#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""论文引用完整性检查：扫 paper_build.md，把"见 X.Y""表 X-Y""图 X-Y""式 (X-Y)"找出来，
逐个确认目标是否真的存在。

    python scripts\\check_paper_refs.py

输出三类：
  A 悬空章节引用   （见 6.4 但 6.4 节不存在）
  B 悬空表/图/式   （表 6-3 但正文没有这张表）
  C 编号跳号       （表 6-1、表 6-3 没有 6-2）
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
MD = ROOT / "paper" / "paper_build.md"


def main() -> int:
    text = MD.read_text(encoding="utf-8")

    # 已定义的章节号：## 6.4 / ### 6.4.5 / ### 2.5.8
    headings = set()
    for m in re.finditer(r"^#{2,4}\s+([0-9]+(?:\.[0-9]+)+)", text, re.M):
        headings.add(m.group(1))
    # 章级也算：只到 X 也算存在
    chapters = set()
    for m in re.finditer(r"^#\s+第([0-9]+)章", text, re.M):
        chapters.add(m.group(1))
    for m in re.finditer(r"^#{2,3}\s+([0-9]+)\.", text, re.M):
        chapters.add(m.group(1))

    def exists(sec: str) -> bool:
        if sec in headings:
            return True
        # 6.4.5 存在时，6.4 也算存在（父节）
        parts = sec.split(".")
        for i in range(len(parts) - 1, 0, -1):
            if ".".join(parts[:i]) in headings:
                return True
        return False

    # 表 / 图 / 式 的定义：<caption> 表 X-Y / 图 X-Y / （X-Y）
    tables = {m.group(1) for m in re.finditer(r"^表\s*([0-9]+-[0-9]+)", text, re.M)}
    tables |= {m.group(1) for m in re.finditer(r"表\s*([0-9]+-[0-9]+)\s*[：:|]", text)}
    figs = {m.group(1) for m in re.finditer(r"图\s*([0-9]+-[0-9]+)", text)}
    eqs = set()
    for m in re.finditer(r"^.*（([0-9]+-[0-9]+)）\*?$", text, re.M):
        eqs.add(m.group(1))
    for m in re.finditer(r"式（([0-9]+-[0-9]+)）", text):
        eqs.add(m.group(1))
    for m in re.finditer(r"\*[^*\n]*（([0-9]+-[0-9]+)）\*", text):
        eqs.add(m.group(1))

    A, B, C = [], [], []

    # A 章节引用
    for m in re.finditer(r"见\s*([0-9]+\.[0-9]+(?:\.[0-9]+)*)", text):
        sec = m.group(1)
        if not exists(sec):
            line = text[:m.start()].count("\n") + 1
            A.append((sec, line))

    # B 表/图/式
    for m in re.finditer(r"表\s*([0-9]+-[0-9]+)", text):
        if m.group(1) not in tables:
            line = text[:m.start()].count("\n") + 1
            B.append(("表", m.group(1), line))
    for m in re.finditer(r"式[（(]([0-9]+-[0-9]+)[）)]", text):
        if m.group(1) not in eqs:
            line = text[:m.start()].count("\n") + 1
            B.append(("式", m.group(1), line))

    # C 跳号
    def gaps(prefix_set, label):
        by_ch = {}
        for n in prefix_set:
            ch, no = n.split("-")
            by_ch.setdefault(ch, set()).add(int(no))
        for ch, nos in by_ch.items():
            mx = max(nos)
            miss = [i for i in range(1, mx + 1) if i not in nos]
            if miss:
                C.append((label, ch, miss))

    gaps(tables, "表")
    gaps(eqs, "式")

    # D 重号：同一个编号被定义两次
    D = []
    for kind, pat in (("表", r"^表\s*([0-9]+-[0-9]+)"), ("式", r"（([0-9]+-[0-9]+)）\*$")):
        seen = {}
        for m in re.finditer(pat, text, re.M):
            num = m.group(1)
            line = text[:m.start()].count("\n") + 1
            seen.setdefault(num, []).append(line)
        for num, lines in seen.items():
            if len(lines) > 1:
                D.append((kind, num, lines))

    print("章节标题数：%d   表：%d   式：%d" % (len(headings), len(tables), len(eqs)))
    print()
    print("A 悬空章节引用：%d 处" % len(A))
    for sec, line in A[:40]:
        print("   L%-5d 见 %s   ← 该节不存在" % (line, sec))
    print()
    print("B 悬空表/式：%d 处" % len(B))
    for kind, num, line in B[:40]:
        print("   L%-5d %s %s   ← 没有定义" % (line, kind, num))
    print()
    print("C 编号跳号：%d 组" % len(C))
    for label, ch, miss in C[:20]:
        print("   %s %s-* 缺 %s" % (label, ch, ", ".join(str(i) for i in miss)))
    print()
    print("D 重号（同一编号定义了两次）：%d 组" % len(D))
    for kind, num, lines in D:
        print("   %s %s  L%s" % (kind, num, ", L".join(str(l) for l in lines)))
    print()
    total = len(A) + len(B)
    print("合计需要处理：%d 处悬空 + %d 组重号" % (total, len(D)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
