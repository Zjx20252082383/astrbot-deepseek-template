# -*- coding: utf-8 -*-
"""重启后四项探针：keep 相同率 / in_cached 分布 / 单轮成本 / system 字符数。

用法（重启之后跑）：
  python tools\_probe_after_restart.py                      # 看今天全部
  python tools\_probe_after_restart.py --since "2026-11-20 18:30"   # 只看重启之后

基线（重启前，11-19）：
  每轮 schema 7,891 字符 / 相邻 keep 相同 122 次、不同 118 次（50.6% 抖动）
  in_cached 均值 2,234 / 命中 21.3% / 单轮 0.025 元 / sys 3,548 字符
"""
import re, sys

LOG = r"E:\Users\zjx\Desktop\deepseek接QQ小号\data\logs\astrbot.log"
SINCE = ""
for a in sys.argv[1:]:
    if a.startswith("--since"):
        SINCE = a.split("=", 1)[1].strip(' "') if "=" in a else ""
if not SINCE and "--since" in sys.argv:
    SINCE = sys.argv[sys.argv.index("--since") + 1]

TS = re.compile(r"^\[(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})\]")
DIAG = re.compile(r"\[cache-diag\].*in_other=(\d+) in_cached=(\d+) out=(\d+) hit=([\d.]+)%")
ANCHOR = re.compile(r"\[diag-anchor\].*sys_final_chars=(\d+)")
KEEP = re.compile(r"\[toolrag\] 动态裁剪 .*?schema (\d+)\u2192(\d+).*?dblk=(\d+).*?保留=([^\s]+)")
REUSE = "[toolrag-sticky] 续轮复用"
APPEND = "[toolrag-sticky] 尾部追加"
COOLDOWN = "[toolrag-sticky] 冷却沿用"

rows = {"diag": 0, "other": 0, "cached": 0, "out": 0, "hit": 0.0,
        "anchor": 0, "sys": 0.0, "keep": 0, "keepsame": 0, "keepdiff": 0,
        "blk1": 0, "blk0": 0, "reuse": 0, "append": 0, "cool": 0}
prev_keep = None
in_cached = []

for line in open(LOG, encoding="utf-8", errors="replace"):
    m = TS.match(line)
    if not m:
        continue
    if SINCE and m.group(1) < SINCE:
        continue
    d = DIAG.search(line)
    if d:
        rows["diag"] += 1
        rows["other"] += int(d.group(1))
        c = int(d.group(2))
        rows["cached"] += c
        rows["out"] += int(d.group(3))
        rows["hit"] += float(d.group(4))
        in_cached.append(c)
    a = ANCHOR.search(line)
    if a:
        rows["anchor"] += 1
        rows["sys"] += int(a.group(1))
    k = KEEP.search(line)
    if k:
        rows["keep"] += 1
        rows["blk1" if int(k.group(3)) >= 1 else "blk0"] += 1
        cur = k.group(4)
        if prev_keep is not None:
            if cur == prev_keep:
                rows["keepsame"] += 1
            else:
                rows["keepdiff"] += 1
        prev_keep = cur
    if REUSE in line:
        rows["reuse"] += 1
    elif APPEND in line:
        rows["append"] += 1
    elif COOLDOWN in line:
        rows["cool"] += 1

n = rows["diag"]
print("=== 探针（%s 之后）===" % (SINCE or "全量"))
if n:
    cost = rows["other"] * 2 / 1e6 + rows["cached"] * 0.1 / 1e6 + rows["out"] * 8 / 1e6
    print("\n[3] 单轮成本")
    print("  请求 %d 次｜未命中 %d token｜命中 %d｜输出 %d"
          % (n, rows["other"], rows["cached"], rows["out"]))
    print("  命中率均值 %.1f%%（基线 21.3%%）" % (rows["hit"] / n))
    print("  单轮 %.4f 元（基线 0.0250）｜合计 %.2f 元｜日化 %.2f 元（按 %.0f 轮/天外推）"
          % (cost / n, cost, cost / n * 233, 233))
    print("\n[2] in_cached 分布（top5）")
    from collections import Counter
    for v, c in Counter(in_cached).most_common(5):
        print("  %6d token × %d 次" % (v, c))
else:
    print("  没有 cache-diag 记录（AstrBot 可能还没重启，或 --since 之后没发消息）")

print("\n[1] keep 相同率")
if rows["keep"]:
    print("  裁剪 %d 次｜相邻相同 %d｜不同 %d（抖动 %.1f%%，基线 50.6%%）"
          % (rows["keep"], rows["keepsame"], rows["keepdiff"],
             100.0 * rows["keepdiff"] / max(1, rows["keepsame"] + rows["keepdiff"])))
    print("  dblk>=1（真的跨了 64token 块）%d 次｜dblk=0 %d 次" % (rows["blk1"], rows["blk0"]))
    print("  续轮复用 %d 次｜尾部追加 %d 次｜冷却沿用 %d 次"
          % (rows["reuse"], rows["append"], rows["cool"]))
else:
    print("  没有工具裁剪记录")

print("\n[4] system 字符数")
if rows["anchor"]:
    print("  均值 %.0f 字符（基线 3,548）｜样本 %d" % (rows["sys"] / rows["anchor"], rows["anchor"]))
else:
    print("  没有 diag-anchor 记录")
