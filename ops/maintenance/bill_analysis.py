# -*- coding: utf-8 -*-
"""把账单和日志合成一份可核对的花费结构，输出 JSON 供建表。
"""
import bisect
import csv
import io
import json
import pathlib
import re
from collections import Counter, defaultdict
from decimal import Decimal

PROJ = pathlib.Path(r"E:\Users\zjx\Desktop\deepseek接QQ小号")
BILL = pathlib.Path(r"C:\Users\zjx\AppData\Local\Temp\coupon_use_flow.csv")
LOG = PROJ / "data" / "logs" / "astrbot.log"
OUT = PROJ / "ops" / "maintenance" / "bill_analysis.json"

DAYS = ("2026-11-19", "2026-11-20")
P_BUSY = {"other": 2.0, "cached": 0.04, "out": 8.0}
P_IDLE = {"other": 1.0, "cached": 0.02, "out": 4.0}

# 1. 账单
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

# 2. 日志
all_lines = LOG.read_text(encoding="utf-8", errors="replace").splitlines()
sel = [ln for ln in all_lines if any(d in ln[:24] for d in DAYS)]
ts_lines = []
for ln in sel:
    m = re.match(r"^\[(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)\]", ln)
    if m:
        ts_lines.append((m.group(1), ln))
times = [x[0] for x in ts_lines]

CD = re.compile(r"\[cache-diag\].*?seq=(\d+).*?ctx_msgs=(\d+).*?"
                r"in_other=(\d+).*?in_cached=(\d+).*?out=(\d+)")
calls = []
for ts, ln in ts_lines:
    m = CD.search(ln)
    if m:
        seq, cm, io_, ic, o = map(int, m.groups())
        calls.append({"t": ts, "seq": seq, "ctx_msgs": cm,
                      "other": io_, "cached": ic, "out": o})

def cost(c, p=P_BUSY):
    return (c["other"] * p["other"] + c["cached"] * p["cached"] + c["out"] * p["out"]) / 1e6

# 3. 归因：人工消息 / 工具 / 定时 / 后台
TOOLS = {
    "post_douyin": "抖音·发作品", "douyin_search": "抖音·搜索", "douyin_feed": "抖音·刷推荐",
    "read_douyin_comments": "抖音·读评论", "douyin_gap": "抖音·验假设",
    "query_schedule": "课表/日程", "send_message_to_user": "主动发消息",
    "write_diary": "写日记", "read_diary": "读日记", "recall_transcript": "翻记忆",
    "remember_commitment": "记承诺", "commitment_delete": "删承诺",
}
USER_MSG = re.compile(r"\[qq\(aiocqhttp\)\] (?:冰裂纹的熵/10000001|Echo/10000003|"
                      r"野生南瓜/10000004)[^:]*: .")
GROUP_MSG = re.compile(r"\[qq\(aiocqhttp\)\][^\n]*?(?:群|900000001)[^\n]*: ")
MORNING = re.compile(r"晨间|简报|日报|daily|morning", re.I)
PATROL = re.compile(r"巡逻|patrol", re.I)
DIARY = re.compile(r"diary|日记", re.I)

def label_for(i):
    """从第 i 行往前找 300 秒内的活动标记。
"""
    end_t = times[i]
    tag = "后台自省/记忆维护"
    for back in range(i, max(-1, i - 60), -1):
        ln = ts_lines[back][1]
        if "cache-diag" in ln:
            continue
        tm = re.search(r"Agent 使用工具: \[([^\]]*)\]", ln)
        if tm:
            names = re.findall(r"'([^']+)'", tm.group(1))
            for n in names:
                if n in TOOLS:
                    return TOOLS[n]
            return "工具·" + ",".join(names[:2])
        if MORNING.search(ln):
            return "定时·晨间简报"
        if PATROL.search(ln):
            return "定时·抖音巡逻"
        if DIARY.search(ln):
            return "定时·日记"
        if USER_MSG.search(ln):
            return "鑫鑫对话"
        if GROUP_MSG.search(ln):
            return "群聊"
    return tag

call_lbl = {}
for i, c in enumerate(calls):
    j = bisect.bisect_left(times, c["t"])
    if j >= len(times) or times[j] != c["t"]:
        j = bisect.bisect_right(times, c["t"]) - 1
    call_lbl[i] = label_for(j)

# 4. 账单行 → 最近一次调用（±120s）
bill_dt = []
call_ts = [c["t"] for c in calls]
for b in bills:
    j = bisect.bisect_right(call_ts, b["t"]) - 1
    lbl = None
    for k in range(j, max(-1, j - 4), -1):
        if k < 0:
            break
        d = abs((Decimal(b["t"][11:13]) - Decimal(calls[k]["t"][11:13])) * 3600)
        if d <= 200:
            lbl = call_lbl[k]
            break
    b["lbl"] = lbl or "无日志对应（续轮/不可见调用）"
    bill_dt.append(b)

# 5. 汇总
def agg(keyfn, valfn=lambda x: x["amt"]):
    d = defaultdict(float)
    n = defaultdict(int)
    for x in bill_dt:
        d[keyfn(x)] += valfn(x)
        n[keyfn(x)] += 1
    return {k: [round(v, 4), n[k]] for k, v in d.items()}

by_day = agg(lambda b: b["t"][:10])
by_hour = agg(lambda b: b["t"][:13])
by_lbl = agg(lambda b: b["lbl"])
by_hour_lbl = defaultdict(lambda: defaultdict(float))
for b in bill_dt:
    by_hour_lbl[b["t"][:13]][b["lbl"]] += b["amt"]

call_by_lbl = defaultdict(float)
call_n_lbl = defaultdict(int)
for i, c in enumerate(calls):
    call_by_lbl[call_lbl[i]] += cost(c)
    call_n_lbl[call_lbl[i]] += 1

tok = {
    "other": sum(c["other"] for c in calls),
    "cached": sum(c["cached"] for c in calls),
    "out": sum(c["out"] for c in calls),
}
tok_cost = {
    "other": tok["other"] * 2.0 / 1e6,
    "cached": tok["cached"] * 0.04 / 1e6,
    "out": tok["out"] * 8.0 / 1e6,
}

top_calls = sorted(((cost(c), c) for c in calls), key=lambda x: -x[0])[:20]

# 6. 抖音相关：发作品连发场景
douyin_dt = [b for b in bill_dt if "抖音" in b["lbl"]]
douyin_win = [b for b in bill_dt if "2026-11-19 15:4" <= b["t"] <= "2026-11-19 16:0"]

data = {
    "tot": round(sum(b["amt"] for b in bill_dt), 4),
    "n_bill": len(bill_dt),
    "n_calls": len(calls),
    "by_day": by_day,
    "by_hour": by_hour,
    "by_lbl": by_lbl,
    "call_by_lbl": {k: [round(v, 4), call_n_lbl[k]] for k, v in call_by_lbl.items()},
    "tok": tok,
    "tok_cost": {k: round(v, 4) for k, v in tok_cost.items()},
    "top_calls": [{"t": c["t"], "cost": round(v, 5), "other": c["other"],
                   "cached": c["cached"], "out": c["out"], "ctx": c["ctx_msgs"],
                   "lbl": call_lbl[i]} for v, c in top_calls[:20]
            for i in [calls.index(c)]],
    "douyin": {"n": len(douyin_dt), "amt": round(sum(b["amt"] for b in douyin_dt), 4)},
    "win_1544_1600": {"n": len(douyin_win), "amt": round(sum(b["amt"] for b in douyin_win), 4)},
    "bal_start": round(bills[0]["bal"], 4),
    "bal_end": round(bills[-1]["bal"], 4),
}
OUT.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")

print(f"账单 {len(bill_dt)} 笔合计 {data['tot']} 元（余额 {data['bal_start']} → {data['bal_end']}）")
print("\n按天:", by_day)
print("\n按活动（账单口径）:")
for k, v in sorted(by_lbl.items(), key=lambda x: -x[1][0]):
    print(f"  {k:26s} {v[0]:7.4f} 元  {v[1]:4d} 笔")
print("\n按活动（日志 token 口径）:")
for k, v in sorted(call_by_lbl.items(), key=lambda x: -x[1]):
    print(f"  {k:26s} {v:7.4f} 元  {call_n_lbl[k]:4d} 次")
print("\ntoken 结构:", tok, "→成本", {k: round(v, 3) for k, v in tok_cost.items()})
print("\n最贵 8 次调用:")
for d in data["top_calls"][:8]:
    print(f"  {d['t']} {d['cost']:.5f} 元 other={d['other']} cached={d['cached']} "
          f"out={d['out']} ctx={d['ctx']} {d['lbl']}")
print("\n抖音合计:", data["douyin"], "15:44-16:00 窗口:", data["win_1544_1600"])
