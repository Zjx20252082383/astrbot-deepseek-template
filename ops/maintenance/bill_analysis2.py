# -*- coding: utf-8 -*-
"""更严格的归因：只认强标记，避免工具名列表污染。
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
OUT = PROJ / "ops" / "maintenance" / "bill_analysis.json"

DAYS = ("2026-11-19", "2026-11-20")
P_BUSY = {"other": 2.0, "cached": 0.04, "out": 8.0}

raw = BILL.read_bytes().decode("utf-8-sig", errors="replace")
rows = list(csv.reader(io.StringIO(raw)))
hdr = [h.strip() for h in rows[0]]
ix = {h: i for i, h in enumerate(hdr)}
bills = []
for r in rows[1:]:
    if not r or not r[0].strip():
        continue
    t = r[ix["处理时间"]].strip()
    if any(t.startswith(d) for d in DAYS):
        bills.append({"t": t, "amt": -float(Decimal(r[ix["处理金额"]].strip())),
                      "bal": float(Decimal(r[ix["当前余额"]].strip()))})

all_lines = LOG.read_text(encoding="utf-8", errors="replace").splitlines()
sel = [ln for ln in all_lines if any(d in ln[:24] for d in DAYS)]
ts_lines = []
for ln in sel:
    m = re.match(r"^\[(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)\]", ln)
    if m:
        ts_lines.append((m.group(1), ln))
times = [x[0] for x in ts_lines]
epoch = [dt.datetime.strptime(t, "%Y-%m-%d %H:%M:%S").timestamp() for t in times]

CD = re.compile(r"\[cache-diag\].*?seq=(\d+).*?ctx_msgs=(\d+).*?"
                r"in_other=(\d+).*?in_cached=(\d+).*?out=(\d+)")
calls = []
for i, (ts, ln) in enumerate(ts_lines):
    m = CD.search(ln)
    if m:
        seq, cm, io_, ic, o = map(int, m.groups())
        calls.append({"i": i, "t": ts, "seq": seq, "ctx_msgs": cm,
                      "other": io_, "cached": ic, "out": o})

def cost(c):
    return (c["other"] * 2.0 + c["cached"] * 0.04 + c["out"] * 8.0) / 1e6

# 强标记
NOISE = re.compile(r"func_tool_manager|TOOL_DEBUG|toolrag|tool_retriever|添加函数调用工具|"
                   r"star_manager|pip_installer|autobackup")
TOOLCALL = re.compile(r"Agent 使用工具: \[([^\]]*)\]")
CRON = re.compile(r"cron-prune|主动轮次|定时任务|cron\.manager")
USERLINE = re.compile(r"\[qq\(aiocqhttp\)\][^\n]*?(?:冰裂纹的熵|10000001)[^\n]*?: (\S.*)$")
GROUPLINE = re.compile(r"\[qq\(aiocqhttp\)\][^\n]*?(?:900000001|群)[^\n]*?: (\S.*)$")
BRIEF = re.compile(r"晨间简报|每日简报|早报")

TOOLS = {
    "post_douyin": "抖音·发作品", "douyin_search": "抖音·搜索", "douyin_feed": "抖音·刷推荐",
    "read_douyin_comments": "抖音·读评论", "douyin_gap": "抖音·验假设",
    "query_schedule": "课表/日程", "send_message_to_user": "主动发消息",
    "write_diary": "日记", "read_diary": "日记", "recall_transcript": "翻记忆",
    "remember_commitment": "承诺", "commitment_delete": "承诺",
    "revise_class_block": "改课表",
}

def label_for(i):
    for back in range(i, max(-1, i - 80), -1):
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
        if um and len(um.group(1).strip()) >= 1:
            return "鑫鑫对话"
        gm = GROUPLINE.search(ln)
        if gm and len(gm.group(1).strip()) >= 1:
            return "群聊"
    return "后台（无触发标记）"

calls_lbl = [label_for(c["i"]) for c in calls]

by_lbl = defaultdict(lambda: [0.0, 0])
for c, l in zip(calls, calls_lbl):
    by_lbl[l][0] += cost(c)
    by_lbl[l][1] += 1

print("日志口径（token 折算，忙时价）按活动：")
for k, v in sorted(by_lbl.items(), key=lambda x: -x[1][0]):
    print(f"  {k:22s} {v[0]:7.4f} 元  {v[1]:4d} 次")

# 账单 → 最近调用（±150 秒）
def tsec(s):
    return dt.datetime.strptime(s, "%Y-%m-%d %H:%M:%S").timestamp()

bill_lbl = []
for b in bills:
    bs = tsec(b["t"])
    j = bisect.bisect_right(epoch, bs) - 1
    lbl = None
    for k in range(j, max(-1, j - 4), -1):
        if k < 0:
            break
        if bs - epoch[k] <= 150 and epoch[k] <= bs:
            lbl = calls_lbl[k] if k < len(calls_lbl) else None
            # 用最近的调用；若该行是调用本身，取它的 label
            break
    if lbl is None:
        lbl = "无日志对应（续轮/其它模型）"
    bill_lbl.append(lbl)

# 注意：calls_lbl 与 calls 一一对应，但索引是 calls 内的序，不是 ts_lines 的 i
# 上面用 k（ts_lines 索引）当 calls 索引不严谨，这里改用“最近调用”的真实映射
call_by_line = {c["i"]: idx for idx, c in enumerate(calls)}
bill_lbl = []
for b in bills:
    bs = tsec(b["t"])
    j = bisect.bisect_right(epoch, bs) - 1
    best = None
    for k in range(j, max(-1, j - 6), -1):
        ci = call_by_line.get(k)
        if ci is not None and bs - epoch[k] <= 150:
            best = calls_lbl[ci]
            break
    bill_lbl.append(best or "无日志对应（续轮/其它模型）")

b_by_lbl = defaultdict(lambda: [0.0, 0])
b_by_day = defaultdict(lambda: [0.0, 0])
b_by_hour = defaultdict(lambda: [0.0, 0])
const_amt = defaultdict(lambda: [0.0, 0])
for b, l in zip(bills, bill_lbl):
    b_by_lbl[l][0] += b["amt"]; b_by_lbl[l][1] += 1
    b_by_day[b["t"][:10]][0] += b["amt"]; b_by_day[b["t"][:10]][1] += 1
    b_by_hour[b["t"][:13]][0] += b["amt"]; b_by_hour[b["t"][:13]][1] += 1
    const_amt[round(b["amt"], 6)][0] += b["amt"]; const_amt[round(b["amt"], 6)][1] += 1

print("\n账单口径按活动：")
for k, v in sorted(b_by_lbl.items(), key=lambda x: -x[1][0]):
    print(f"  {k:22s} {v[0]:7.4f} 元  {v[1]:4d} 笔")

print("\n出现最多的单笔金额（说明是同一类固定开销在重复）：")
for a, v in sorted(const_amt.items(), key=lambda x: -x[1][1])[:6]:
    print(f"  {a:.6f} 元 × {v[1]:3d} 笔 = {v[0]:.4f} 元")

data = {
    "tot": round(sum(b["amt"] for b in bills), 4),
    "n_bill": len(bills),
    "n_calls": len(calls),
    "by_day": {k: [round(v[0], 4), v[1]] for k, v in b_by_day.items()},
    "by_hour": {k: [round(v[0], 4), v[1]] for k, v in sorted(b_by_hour.items())},
    "by_lbl_bill": {k: [round(v[0], 4), v[1]] for k, v in sorted(b_by_lbl.items(), key=lambda x: -x[1][0])},
    "by_lbl_log": {k: [round(v[0], 4), v[1]] for k, v in sorted(by_lbl.items(), key=lambda x: -x[1][0])},
    "const_amt": {f"{a:.6f}": [round(v[0], 4), v[1]] for a, v in
                  sorted(const_amt.items(), key=lambda x: -x[1][1])[:6]},
    "tok": {"other": sum(c["other"] for c in calls),
            "cached": sum(c["cached"] for c in calls),
            "out": sum(c["out"] for c in calls)},
    "bal": [round(bills[0]["bal"], 4), round(bills[-1]["bal"], 4)],
    "top_calls": [{"t": c["t"], "cost": round(cost(c), 5), "other": c["other"],
                   "cached": c["cached"], "out": c["out"], "ctx": c["ctx_msgs"],
                   "lbl": calls_lbl[i]} for i, c in
                  sorted(enumerate(calls), key=lambda x: -cost(x[1]))[:20]],
}
OUT.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
print("\n合计", data["tot"], "余额", data["bal"])
print("token", data["tok"])
print("已写", OUT)
