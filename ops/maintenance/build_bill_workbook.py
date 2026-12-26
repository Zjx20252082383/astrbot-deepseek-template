# -*- coding: utf-8 -*-
"""生成《两天花费明细》工作簿：结论 / 按天 / 按小时 / 按活动 / 贵调用。
"""
import bisect
import csv
import datetime as dt
import io
import pathlib
import re
from collections import defaultdict
from decimal import Decimal

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

PROJ = pathlib.Path(r"E:\Users\zjx\Desktop\deepseek接QQ小号")
BILL = pathlib.Path(r"C:\Users\zjx\AppData\Local\Temp\coupon_use_flow.csv")
LOG = PROJ / "data" / "logs" / "astrbot.log"
XLSX = PROJ / "两天花费明细_1119-1120.xlsx"
DAYS = ("2026-11-19", "2026-11-20")

# ---------- 账单 ----------
raw = BILL.read_bytes().decode("utf-8-sig", errors="replace")
rows = list(csv.reader(io.StringIO(raw)))
hdr = [h.strip() for h in rows[0]]
ix = {h: i for i, h in enumerate(hdr)}
bills = [{"t": r[ix["处理时间"]].strip(),
          "amt": -float(Decimal(r[ix["处理金额"]].strip())),
          "bal": float(Decimal(r[ix["当前余额"]].strip()))}
         for r in rows[1:] if r and r[0].strip()
         and any(r[ix["处理时间"]].strip().startswith(d) for d in DAYS)]

# ---------- 日志 ----------
lines = LOG.read_text(encoding="utf-8", errors="replace").splitlines()
ts_lines = []
for ln in lines:
    if not any(d in ln[:24] for d in DAYS):
        continue
    m = re.match(r"^\[(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)\]", ln)
    if m:
        ts_lines.append((m.group(1), ln))
times = [x[0] for x in ts_lines]

CD = re.compile(r"\[cache-diag\].*?(?:ctx_msgs=(\d+).*?)?in_other=(\d+).*?in_cached=(\d+).*?out=(\d+)")
calls = []
for ts, ln in ts_lines:
    m = CD.search(ln)
    if m:
        cm = int(m.group(1)) if m.group(1) else 0
        o, cd, ou = map(int, m.groups()[1:])
        calls.append({"t": ts, "ctx": cm, "other": o, "cached": cd, "out": ou})

def bucket(ts):
    return ts[:15] + str(int(ts[15:16]) // 5 * 5)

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

for c in calls:
    j = bisect.bisect_left(times, c["t"])
    if j >= len(times) or times[j] != c["t"]:
        j = bisect.bisect_right(times, c["t"]) - 1
    c["lbl"] = label_at(j)
    c["cost"] = (c["other"] * 2.0 + c["cached"] * 0.04 + c["out"] * 8.0) / 1e6

# ---------- 5 分钟窗口分摊 ----------
call_bk = defaultdict(list)
for c in calls:
    call_bk[bucket(c["t"])].append(c)
bill_bk = defaultdict(list)
for b in bills:
    bill_bk[bucket(b["t"])].append(b)

alloc = defaultdict(float)
orphan = 0.0
for bk, bl in bill_bk.items():
    cs = call_bk.get(bk)
    if not cs:
        orphan += sum(x["amt"] for x in bl)
        continue
    share = sum(x["amt"] for x in bl) / len(cs)
    for c in cs:
        alloc[c["lbl"]] += share

by_day = defaultdict(lambda: [0.0, 0])
for b in bills:
    by_day[b["t"][:10]][0] += b["amt"]
    by_day[b["t"][:10]][1] += 1

by_hour = defaultdict(lambda: [0.0, 0, 0, 0, 0])
for b in bills:
    h = by_hour[b["t"][:13]]
    h[0] += b["amt"]
    h[1] += 1
for c in calls:
    h = by_hour[c["t"][:13]]
    h[2] += c["other"]; h[3] += c["cached"]; h[4] += c["out"]

tot = sum(b["amt"] for b in bills)
tok = {"other": sum(c["other"] for c in calls), "cached": sum(c["cached"] for c in calls),
       "out": sum(c["out"] for c in calls)}
tok_cost = {"other": tok["other"] * 2 / 1e6, "cached": tok["cached"] * 0.04 / 1e6,
            "out": tok["out"] * 8 / 1e6}
log_total = sum(tok_cost.values())

top = sorted(calls, key=lambda c: -c["cost"])[:20]

# ---------- 样式 ----------
HDR_FILL = PatternFill("solid", fgColor="1F3864")
HDR_FONT = Font(color="FFFFFF", bold=True, size=11)
SUB_FILL = PatternFill("solid", fgColor="D9E1F2")
THIN = Side(style="thin", color="A6A6A6")
BOX = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
MONEY = "#,##0.00##"
NUM = "#,##0"


def style_header(ws, row=1, ncol=5):
    for c in range(1, ncol + 1):
        cell = ws.cell(row=row, column=c)
        cell.fill = HDR_FILL
        cell.font = HDR_FONT
        cell.alignment = Alignment(horizontal="center", vertical="center")
        cell.border = BOX
    ws.row_dimensions[row].height = 22


def widths(ws, spec):
    for col, w in spec.items():
        ws.column_dimensions[col].width = w


wb = Workbook()

# ---------- 1. 结论 ----------
ws = wb.active
ws.title = "结论"
ws["A1"] = "百炼扣费复盘：2026-11-19 ~ 11-20"
ws["A1"].font = Font(bold=True, size=14)
ws["A2"] = ("数据来源：阿里云百炼代金券流水（600 笔）+ AstrBot 运行日志（[cache-diag] 真实 token）。"
            "金额为代金券实际抵扣，单位：元。")
ws["A2"].font = Font(size=9, color="666666")

facts = [
    ("两天合计", f"{tot:.4f} 元", f"{len(bills)} 笔扣费，余额 {bills[0]['bal']:.4f} → {bills[-1]['bal']:.4f}"),
    ("11-19", f"{by_day['2026-11-19'][0]:.4f} 元", f"{by_day['2026-11-19'][1]} 笔，占 {by_day['2026-11-19'][0]/tot*100:.1f}%"),
    ("11-20", f"{by_day['2026-11-20'][0]:.4f} 元", f"{by_day['2026-11-20'][1]} 笔，占 {by_day['2026-11-20'][0]/tot*100:.1f}%"),
    ("最贵时段", "11-19 15 时 1.5917 元", "连续发作品、反复确认那一段；13 时 0.8085 元次之"),
    ("可见调用", f"{len(calls)} 次", f"折算 {log_total:.4f} 元，占账单 {log_total/tot*100:.1f}%；其余为续轮/记忆提炼等日志不可见调用"),
]
r = 4
for k, v, note in facts:
    ws.cell(row=r, column=1, value=k).font = Font(bold=True)
    ws.cell(row=r, column=2, value=v)
    ws.cell(row=r, column=3, value=note).font = Font(size=9, color="666666")
    r += 1

ws.cell(row=r + 1, column=1, value="钱到底花在哪种 token 上").font = Font(bold=True, size=12)
r += 2
tok_rows = [
    ("输入·未命中缓存", tok["other"], 2.0, tok_cost["other"]),
    ("输入·命中缓存", tok["cached"], 0.04, tok_cost["cached"]),
    ("输出", tok["out"], 8.0, tok_cost["out"]),
]
ws.cell(row=r, column=1, value="token 类别")
ws.cell(row=r, column=2, value="tokens")
ws.cell(row=r, column=3, value="单价（元/百万）")
ws.cell(row=r, column=4, value="折算金额（元）")
ws.cell(row=r, column=5, value="占可解释成本")
style_header(ws, r, 5)
r += 1
for name, n, price, money in tok_rows:
    ws.cell(row=r, column=1, value=name)
    ws.cell(row=r, column=2, value=n).number_format = NUM
    ws.cell(row=r, column=3, value=price)
    ws.cell(row=r, column=4, value=round(money, 4)).number_format = MONEY
    ws.cell(row=r, column=5, value=f"=D{r}/$D${r+3}").number_format = "0.0%"
    r += 1
ws.cell(row=r, column=1, value="合计").font = Font(bold=True)
ws.cell(row=r, column=4, value=f"=SUM(D{r-3}:D{r-1})").number_format = MONEY
ws.cell(row=r, column=4).font = Font(bold=True)
for c in range(1, 6):
    ws.cell(row=r, column=c).border = Border(left=THIN, right=THIN, bottom=THIN, top=Side(style="double"))

ws.cell(row=r + 2, column=1, value="结论").font = Font(bold=True, size=12)
concl = [
    "1. 这笔钱基本不是「工具跑出来的」，是「聊天时把上下文送进模型」的输入费：可解释部分里未命中输入占九成。",
    "2. 缓存命中价只有输入价的 2%，所以命中率决定同样历史算原价还是几乎免费；两天命中率约 22%，仍有大量原价输入。",
    "3. 峰值 15 点那 1.59 元，来自 15:44-15:56 连续 9 次「发」——同一件事每确认一次就重发一遍完整上下文。",
    "4. 抖音本身不贵：搜索约 0.05 元/次，刷推荐、巡逻都是零头；贵的是「每次都要把 49 条上下文重新算一遍」。",
]
r += 3
for t in concl:
    ws.cell(row=r, column=1, value=t)
    r += 1

ws.cell(row=r + 1, column=1, value="怎么省（按收益排序）").font = Font(bold=True, size=12)
saves = [
    ("① 上下文瘦身", "ctx_msgs 长期卡在 49 条（约 1.8 万 token/轮）。截断从 21 轮降到 12 轮，输入降约三成，两天约省 1.2 元。", "高"),
    ("② 合并确认轮", "连发/反复改的场景一次确认批量执行，别一句「发」重开一轮。15 点那段的 1.05 元至少能省一半。", "高"),
    ("③ 记忆提炼节流", "每轮对话都提炼一次记忆，是不可见调用的主要来源。改成空闲 30 分钟批量提炼，两天约省 0.5-1 元。", "中高"),
    ("④ 护住前缀缓存", "工具集、系统提示别每轮变；换话题才整套切换。命中率每涨 10 个点，两天省约 0.2 元。", "中"),
    ("⑤ 挪到闲时", "闲时单价五折（1 / 0.02 / 4 元每百万）。日记、索引、摘要这类非实时任务放 00:00-08:00，单价直接减半。", "中（低量）"),
    ("⑥ 抖音保持现状", "巡逻与搜索已经很便宜，不必为省这点钱牺牲她的日常；真正要盯的是每轮上下文长度。", "低"),
]
r += 2
ws.cell(row=r, column=1, value="措施")
ws.cell(row=r, column=2, value="做法与量级")
ws.cell(row=r, column=3, value="优先级")
ws.cell(row=r, column=4, value="备注")
style_header(ws, r, 4)
r += 1
for name, how, pr, note in [(s[0], s[1], s[2], "") for s in saves] if False else []:
    pass
for name, how, pr in saves:
    ws.cell(row=r, column=1, value=name).font = Font(bold=True)
    ws.cell(row=r, column=2, value=how).alignment = Alignment(wrap_text=True, vertical="top")
    ws.cell(row=r, column=3, value=pr).alignment = Alignment(horizontal="center")
    ws.merge_cells(start_row=r, start_column=2, end_row=r, end_column=2)
    ws.row_dimensions[r].height = 46
    r += 1
widths(ws, {"A": 18, "B": 96, "C": 10, "D": 46})

# ---------- 2. 按天 ----------
ws = wb.create_sheet("按天")
ws.append(["日期", "扣费（元）", "笔数", "占两天", "当日余额末"])
style_header(ws, 1, 5)
r = 2
for d in sorted(by_day):
    ws.cell(row=r, column=1, value=d)
    ws.cell(row=r, column=2, value=round(by_day[d][0], 4)).number_format = MONEY
    ws.cell(row=r, column=3, value=by_day[d][1]).number_format = NUM
    ws.cell(row=r, column=4, value=f"=B{r}/$B${2+len(by_day)}").number_format = "0.0%"
    ws.cell(row=r, column=5, value=round([b for b in bills if b["t"].startswith(d)][-1]["bal"], 4)).number_format = MONEY
    r += 1
ws.cell(row=r, column=1, value="合计").font = Font(bold=True)
ws.cell(row=r, column=2, value=f"=SUM(B2:B{r-1})").number_format = MONEY
ws.cell(row=r, column=2).font = Font(bold=True)
ws.cell(row=r, column=3, value=f"=SUM(C2:C{r-1})").number_format = NUM
for c in range(1, 6):
    ws.cell(row=r, column=c).border = Border(left=THIN, right=THIN, top=Side(style="double"), bottom=THIN)
widths(ws, {"A": 14, "B": 14, "C": 10, "D": 10, "E": 16})

# ---------- 3. 按小时 ----------
ws = wb.create_sheet("按小时")
ws.append(["小时", "扣费（元）", "笔数", "未命中输入 tokens", "命中输入 tokens", "输出 tokens", "占两天"])
style_header(ws, 1, 7)
r = 2
last = 2 + len(by_hour)
for h in sorted(by_hour):
    v = by_hour[h]
    ws.cell(row=r, column=1, value=h)
    ws.cell(row=r, column=2, value=round(v[0], 4)).number_format = MONEY
    ws.cell(row=r, column=3, value=v[1]).number_format = NUM
    ws.cell(row=r, column=4, value=v[2]).number_format = NUM
    ws.cell(row=r, column=5, value=v[3]).number_format = NUM
    ws.cell(row=r, column=6, value=v[4]).number_format = NUM
    ws.cell(row=r, column=7, value=f"=B{r}/$B${last}").number_format = "0.0%"
    r += 1
ws.cell(row=r, column=1, value="合计").font = Font(bold=True)
for col, letter in ((2, "B"), (3, "C"), (4, "D"), (5, "E"), (6, "F")):
    cell = ws.cell(row=r, column=col, value=f"=SUM({letter}2:{letter}{r-1})")
    cell.number_format = MONEY if col == 2 else NUM
ws.cell(row=r, column=2).font = Font(bold=True)
for c in range(1, 8):
    ws.cell(row=r, column=c).border = Border(left=THIN, right=THIN, top=Side(style="double"), bottom=THIN)
ws.freeze_panes = "A2"
widths(ws, {"A": 16, "B": 12, "C": 8, "D": 18, "E": 18, "F": 12, "G": 10})

# ---------- 4. 按活动 ----------
ws = wb.create_sheet("按活动")
ws.append(["活动", "分摊金额（元）", "占两天", "说明"])
style_header(ws, 1, 4)
r = 2
last = 3 + len(alloc)
notes = {
    "鑫鑫对话": "真人聊天的输入费，含每轮 49 条上下文重算",
    "抖音·发作品": "连发/反复确认那段的重复上下文",
    "抖音·搜索": "搜索后读结果，约 0.05 元/次",
    "课表/日程": "查课表、改课表",
    "工具·revise_class_block": "改课表工具链",
    "主动发消息": "定时主动轮次",
}
for k, v in sorted(alloc.items(), key=lambda x: -x[1]):
    ws.cell(row=r, column=1, value=k)
    ws.cell(row=r, column=2, value=round(v, 4)).number_format = MONEY
    ws.cell(row=r, column=3, value=f"=B{r}/$B${last}").number_format = "0.0%"
    ws.cell(row=r, column=4, value=notes.get(k, "按 5 分钟窗口内调用分摊")).font = Font(size=9, color="666666")
    r += 1
ws.cell(row=r, column=1, value="无可见调用的窗口").font = Font(bold=True)
ws.cell(row=r, column=2, value=round(orphan, 4)).number_format = MONEY
ws.cell(row=r, column=3, value=f"=B{r}/$B${last}").number_format = "0.0%"
ws.cell(row=r, column=4, value="有扣费但该 5 分钟窗口日志里没有 [cache-diag]，多为续轮或记忆提炼").font = Font(size=9, color="666666")
r += 1
ws.cell(row=r, column=1, value="合计").font = Font(bold=True)
ws.cell(row=r, column=2, value=f"=SUM(B2:B{r-1})").number_format = MONEY
ws.cell(row=r, column=2).font = Font(bold=True)
for c in range(1, 5):
    ws.cell(row=r, column=c).border = Border(left=THIN, right=THIN, top=Side(style="double"), bottom=THIN)
widths(ws, {"A": 22, "B": 15, "C": 10, "D": 70})

# ---------- 5. 贵调用 ----------
ws = wb.create_sheet("单次最贵")
ws.append(["完成时间", "折算金额（元）", "未命中输入", "命中输入", "输出", "上下文条数", "活动"])
style_header(ws, 1, 7)
r = 2
for c in top:
    ws.cell(row=r, column=1, value=c["t"])
    ws.cell(row=r, column=2, value=round(c["cost"], 5)).number_format = "0.00000"
    ws.cell(row=r, column=3, value=c["other"]).number_format = NUM
    ws.cell(row=r, column=4, value=c["cached"]).number_format = NUM
    ws.cell(row=r, column=5, value=c["out"]).number_format = NUM
    ws.cell(row=r, column=6, value=c["ctx"]).number_format = NUM
    ws.cell(row=r, column=7, value=c["lbl"])
    r += 1
ws.freeze_panes = "A2"
widths(ws, {"A": 20, "B": 15, "C": 14, "D": 14, "E": 10, "F": 12, "G": 22})

wb.save(XLSX)
print("已写", XLSX, XLSX.stat().st_size, "bytes")
print(f"账单合计 {tot:.4f}，可见调用折算 {log_total:.4f}，不可见 {tot - log_total:.4f}")
print("token", tok)
print("按活动：")
for k, v in sorted(alloc.items(), key=lambda x: -x[1]):
    print(f"  {k:20s} {v:7.4f} 元 {v/tot*100:5.1f}%")
print(f"  无可见调用窗口 {orphan:.4f} 元 {orphan/tot*100:.1f}%")
