# -*- coding: utf-8 -*-
"""按 5 分钟窗口把账单金额分摊到窗口内调用所属的活动，检验比例是否自洽。
"""
import bisect
import csv
import datetime as dt
import io
import json
import pathlib
import re
from collections import defaultdict
from decimal import Decimal

PROJ = pathlib.Path(r"E:\Users\zjx\Desktop\deepseek接QQ小号")
BILL = pathlib.Path(r"C:\Users\zjx\AppData\Local\Temp\coupon_use_flow.csv")
LOG = PROJ / "data" / "logs" / "astrbot.log"
DAYS = ("2026-11-19", "2026-11-20")

raw = BILL.read_bytes().decode("utf-8-sig", errors="replace")
rows = list(csv.reader(io.StringIO(raw)))
hdr = [h.strip() for h in rows[0]]
ix = {h: i for i, h in enumerate(hdr)}
bills = [{"t": r[ix["处理时间"]].strip(),
          "amt": -float(Decimal(r[ix["处理金额"]].strip()))}
         for r in rows[1:] if r and r[0].strip()
         and any(r[ix["处理时间"]].strip().startswith(d) for d in DAYS)]

lines = LOG.read_text(encoding="utf-8", errors="replace").splitlines()
ts_lines = []
for ln in lines:
    if not any(d in ln[:24] for d in DAYS):
        continue
    m = re.match(r"^\[(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)\]", ln)
    if m:
        ts_lines.append((m.group(1), ln))
times = [x[0] for x in ts_lines]

CD = re.compile(r"\[cache-diag\].*?in_other=(\d+).*?in_cached=(\d+).*?out=(\d+)")
calls = []
for ts, ln in ts_lines:
    m = CD.search(ln)
    if m:
        o, cd, ou = map(int, m.groups())
        calls.append({"t": ts, "other": o, "cached": cd, "out": ou})

def bucket(ts):
    return ts[:15] + str(int(ts[15:16]) // 5 * 5)

# 归因（强标记，同 v2）
NOISE = re.compile(r"func_tool_manager|TOOL_DEBUG|toolrag|tool_retriever|添加函数调用工具|"
                   r"star_manager|pip_installer|autobackup")
TOOLCALL = re.compile(r"Agent 使用工具: \[([^\]]*)\]")
CRON = re.compile(r"cron-prune|主动轮次|cron\.manager")
USERLINE = re.compile(r"\[qq\(aiocqhttp\)\][^\n]*?(?:冰裂纹的熵|10000001)[^\n]*?: (\S.*)$")
BRIEF = re.compile(r"晨间简报|每日简报")
TOOLS = {"post_douyin": "抖音·发作品", "douyin_search": "抖音·搜索",
         "douyin_feed": "抖音·刷推荐", "read_douyin_comments": "抖音·读评论",
         "query_schedule": "课表/日程", "send_message_to_user": "主动发消息",
         "write_diary": "日记", "read_diary": "日记", "recall_transcript": "翻记忆"}

def label_at(idx):
    for back in range(idx, max(-1, idx - 80), -1):
        ln = ts_lines[back][1]
        if "cache-diag" in ln or NOISE.search(ln):
            continue
        if CRON.search(ln):
            return "定时·主动轮次"
        if BRIEF.search(ln):
            return "定时·晨间简报"
        tm = TOOLCALL.search(ln)
        if tm:
            names = re.findall(r"'([^']+)'", tm.group(1))
            for n in names:
                if n in TOOLS:
                    return TOOLS[n]
            return "工具·" + ",".join(names[:2])
        um = USERLINE.search(ln)
        if um and um.group(1).strip():
            return "鑫鑫对话"
    return "后台（无触发标记）"

call_bucket = defaultdict(list)
for c in calls:
    j = bisect.bisect_left(times, c["t"])
    if j >= len(times) or times[j] != c["t"]:
        j = bisect.bisect_right(times, c["t"]) - 1
    call_bucket[bucket(c["t"])].append(label_at(j))

bill_bucket = defaultdict(float)
bill_bucket_n = defaultdict(int)
for b in bills:
    bill_bucket[bucket(b["t"])] += b["amt"]
    bill_bucket_n[bucket(b["t"])] += 1

alloc = defaultdict(float)
orphan = 0.0
orphan_buckets = []
for bk, amt in bill_bucket.items():
    labels = call_bucket.get(bk) or call_bucket.get(bucket(bk)) or []
    if not labels:
        # 容忍跨 5 分钟边界
        nb = [bucket(c["t"]) for c in calls if abs((dt.datetime.strptime(c["t"], "%Y-%m-%d %H:%M:%S")
                                                    - dt.datetime.strptime(bk + ":00", "%Y-%m-%d %H:%M:%S")
                                                    ).total_seconds()) <= 300]
        labels = []
    if not labels:
        orphan += amt
        orphan_buckets.append((bk, round(amt, 4), bill_bucket_n[bk]))
        continue
    share = 1.0 / len(labels)
    for l in labels:
        alloc[l] += amt * share

print(f"账单 {len(bills)} 笔 / 可见调用 {len(calls)} 次；平均每笔可见调用对应 "
      f"{len(bills) / max(1, len(calls)):.2f} 笔账单行")
print("\n按活动分摊（5 分钟窗口口径）：")
for k, v in sorted(alloc.items(), key=lambda x: -x[1]):
    print(f"  {k:22s} {v:7.4f} 元  {v / sum(bill_bucket.values()) * 100:5.1f}%")
print(f"\n无可见调用的窗口合计 {orphan:.4f} 元（{len(orphan_buckets)} 个窗口）")
for o in sorted(orphan_buckets, key=lambda x: -x[1])[:6]:
    print("   ", o)

# 每个活动的人均成本
print("\n每 5 分钟窗口内的调用数分布：")
n_dist = defaultdict(int)
for bk in bill_bucket:
    n_dist[len(call_bucket.get(bk, []))] += 1
for k in sorted(n_dist)[:8]:
    print(f"  窗口内有 {k} 次调用: {n_dist[k]} 个窗口")
