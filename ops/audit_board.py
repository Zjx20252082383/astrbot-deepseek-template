# -*- coding: utf-8 -*-
"""把 data/plugin_data/shihai 下的账本一次性摆成一张单页看板：
念头流（LLM 每次的输入与输出、全部结局）、开口漏斗、日常格栅、题材热力、
SNF 双栏、三本账对账、Q 表归因。

不联网、不依赖图表库：打开就是本地文件，数据一条都不出去。

用法（仓库根目录）：
    python ops\\audit_board.py # 生成 docs\\审计看板.html
    python ops\\audit_board.py --open # 生成并直接打开
    python ops\\audit_board.py --out 别处.html
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from collections import Counter, defaultdict
from datetime import datetime, timedelta

# 控制台用 pythonw 跑（server 无窗口），那时 sys.stdout 是 None，
# 直接 .reconfigure 会抛 'NoneType' object has no attribute 'reconfigure'，
if sys.stdout is not None:
    sys.stdout.reconfigure(encoding="utf-8")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data", "plugin_data", "shihai")
SCHED = os.path.join(ROOT, "src", "plugins", "astrbot_plugin_shihai_behavior", "schedule.json")


# ---------------------------------------------------------------- 读账本
def read_jsonl(name: str) -> list[dict]:
    p = os.path.join(DATA, name)
    if not os.path.exists(p):
        return []
    rows = []
    with open(p, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except Exception:
                continue
    return rows


def read_json(name: str):
    p = os.path.join(DATA, name)
    if not os.path.exists(p):
        return None
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def ts2t(ts, fmt="%m-%d %H:%M") -> str:
    try:
        return time.strftime(fmt, time.localtime(float(ts)))
    except Exception:
        return ""


# ---------------------------------------------------------------- 各视图
def build_thoughts() -> list[dict]:
    rows = read_jsonl("thought_trace.jsonl")
    outs: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        if r.get("kind") == "outcome":
            outs[str(r.get("tid", ""))].append(r)
    items = []
    for r in rows:
        if r.get("kind") != "llm":
            continue
        fate = outs.get(str(r.get("tid", "")), [])
        stage_cn = {"dup_rewrite": "打回重写", "privacy_gate": "隐私闸拦下",
                    "privacy_pass": "过隐私闸", "final": "收口"}
        finals = [f for f in fate if f.get("stage") == "final"]
        oc = str(finals[-1].get("outcome", "")) if finals else ""
        oc_cn = {"spoken": "说出口", "silence": "选择沉默", "failed": "失败"}.get(oc, oc)
        items.append({
            "t": r.get("t", ""),
            "action": r.get("action", ""),
            "caller": r.get("caller", ""),
            "intent": r.get("intent", ""),
            "attempt": r.get("attempt", 1),
            "dur": r.get("dur_ms", 0),
            "out_n": r.get("output_n", 0),
            "sys_n": r.get("system_n", 0),
            "output": str(r.get("output", "")),
            "system": str(r.get("system", "")),
            "prompt": str(r.get("prompt", "")),
            "err": r.get("err"),
            "tags": [stage_cn.get(str(f.get("stage", "")), str(f.get("stage", "")))
                     for f in fate],
            "fate": oc_cn,
            "fate_detail": (str(finals[-1].get("why") or finals[-1].get("error")
                                 or finals[-1].get("text") or "") if finals else ""),
            "gated": any(f.get("stage") == "privacy_gate" for f in fate),
            "rewritten": any(f.get("stage") == "dup_rewrite" for f in fate),
        })
    return items[-200:]


def build_funnel() -> dict:
    fe = read_jsonl("fire_eval.jsonl")
    cnt = Counter(str(r.get("kind", "")) for r in fe)
    total = len(fe)
    dec = read_jsonl("decisions.jsonl")
    d_speak = sum(1 for r in dec if str(r.get("decision")) == "speak")
    d_hold = sum(1 for r in dec if str(r.get("decision")) == "hold")
    u = 0.0
    thr = 0.0
    st = read_json("mind_state.json") or {}
    try:
        u = float(st.get("urge", 0) or 0)
        thr = float((st.get("theta") or {}).get("fire_threshold", 0) or 0)
    except Exception:
        pass
    # 有 fire_eval 时以"最近一次真实开火评估"的 u/θ 为准：
    # mind_state 里的 urge 刚放过一次就被扣掉，直接读会显示成 0.00，看着像坏了。
    if fe:
        last = fe[-1]
        try:
            u = float(last.get("u", u) or u)
            thr = float(last.get("thr", thr) or thr)
        except Exception:
            pass
    layers = [
        {"name": "全部评估", "n": total, "note": "fire_eval.jsonl 每一行都算一次评估"},
        {"name": "过自我否决", "n": total - cnt.get("ego_block", 0), "note": "ego_block 是她自己否掉"},
        {"name": "过抑制期", "n": total - cnt.get("ego_block", 0) - cnt.get("suppressed", 0),
         "note": "suppressed = 还在安静窗口里"},
        {"name": "过待发", "n": total - cnt.get("ego_block", 0) - cnt.get("suppressed", 0)
         - cnt.get("pending", 0), "note": "pending = 定了要发但还没落到手上"},
        {"name": "真放行", "n": cnt.get("fire", 0), "note": "越线并放行"},
    ]
    return {"total": total, "kinds": dict(cnt), "layers": layers,
            "dec_speak": d_speak, "dec_hold": d_hold, "u": u, "thr": thr,
            "gap": round(thr - u, 3)}


def _hours(hhmm: str):
    try:
        a, b = hhmm.split(":")
        return int(a) + int(b) / 60.0
    except Exception:
        return None


def build_grid() -> dict:
    sched = None
    if os.path.exists(SCHED):
        try:
            sched = json.load(open(SCHED, encoding="utf-8"))
        except Exception:
            sched = None
    ledger = read_jsonl("self_ledger.jsonl")
    dec = read_jsonl("decisions.jsonl")

    days = []
    today = datetime.now().date()
    for i in range(7, -1, -1):
        days.append((today - timedelta(days=i)).isoformat())

    # 课表窗口：courses(weekday 1=周一) × blocks 节次→时段
    blocks = (sched or {}).get("blocks") or {}
    courses = (sched or {}).get("courses") or []
    week1 = None
    try:
        week1 = datetime.strptime((sched or {}).get("meta", {}).get("week1_monday", ""), "%Y-%m-%d").date()
    except Exception:
        week1 = None

    course_cells = []
    for d in days:
        dd = datetime.strptime(d, "%Y-%m-%d").date()
        wk = ((dd - week1).days // 7 + 1) if week1 else None
        for c in courses:
            if int(c.get("weekday", 0)) != dd.isoweekday():
                continue
            rng = c.get("week_range") or [1, 99]
            if wk is not None and not (rng[0] <= wk <= rng[1]):
                continue
            par = str(c.get("parity", "all"))
            if wk is not None and ((par == "even" and wk % 2) or (par == "odd" and wk % 2 == 0)):
                continue
            s = blocks.get(f"{c.get('start')}-{c.get('end')}") or {}
            e = s
            a, b = _hours(s.get("start", "")), _hours(e.get("end", ""))
            if a is None or b is None:
                continue
            course_cells.append({"day": d, "from": a, "to": b,
                                 "label": str(c.get("short") or c.get("name") or "")[:6]})

    events = []
    for r in ledger:
        when = str(r.get("when", ""))
        d = when[:10]
        if d not in days:
            continue
        ev = _hours(when[11:16]) if len(when) >= 16 else None
        if ev is None:
            continue
        events.append({"day": d, "at": ev, "kind": "产出",
                       "label": str(r.get("label", ""))[:14],
                       "text": str(r.get("text", ""))[:120]})
    for r in dec:
        t = str(r.get("ts_text", ""))[:16]
        d = t[:10]
        if d not in days or not t:
            continue
        ev = _hours(t[11:16])
        if ev is None:
            continue
        surf = str(r.get("surface", ""))
        dec_v = str(r.get("decision", ""))
        if dec_v != "speak":
            continue
        events.append({"day": d, "at": ev, "kind": "外发" if surf != "reactive" else "被动",
                       "label": f"{surf or '?'}", "text": str(r.get("why", ""))[:80]})
    return {"days": days, "courses": course_cells, "events": events}


THEMES = [
    ("猫", ("猫", "喵", "橘")), ("晴天", ("晴天", "雨", "云", "太阳")),
    ("课业", ("课", "微积分", "数据结构", "考试", "作业", "图书馆")),
    ("抖音", ("抖音", "视频", "刷")), ("电路", ("电路", "焊", "板子", "芯片")),
    ("吃与睡", ("吃", "饭", "睡", "困", "夜")), ("其他", ()),
]


def _theme(text: str) -> str:
    s = str(text or "")
    for name, kws in THEMES:
        if not kws:
            break
        if any(k in s for k in kws):
            return name
    return "其他"


def build_heat() -> dict:
    arts = read_json("recent_artifacts.json")
    marks = []
    if isinstance(arts, dict):
        for k, v in arts.items():
            if isinstance(v, list):
                marks = v
                break
    if not marks:
        # 退路：从 audit 里捞真实产出（说说/画/歌）
        for r in read_jsonl("shihai_audit.jsonl"):
            a = str(r.get("action", ""))
            if any(x in a for x in ("post_feed", "draw_share", "sing_cover")):
                marks.append({"kind": a, "text": str(r.get("text", ""))[:60],
                              "ts": r.get("ts")})
    rows = []
    for m in marks[-30:]:
        if not isinstance(m, dict):
            continue
        rows.append({"kind": str(m.get("kind", ""))[:10],
                     "t": ts2t(m.get("ts") or m.get("time")) if (m.get("ts") or m.get("time")) else "",
                     "text": str(m.get("text", ""))[:40],
                     "theme": _theme(str(m.get("text", "")))})
    cnt = Counter(r["theme"] for r in rows)
    dup = {k: v for k, v in cnt.items() if v >= 2}
    return {"rows": rows, "themes": [t[0] for t in THEMES], "count": dict(cnt),
            "dup": dup, "n": len(rows)}


def build_snf() -> list[dict]:
    rows = read_jsonl("snf_samples.jsonl")
    out = []
    for r in rows[-30:]:
        out.append({"t": ts2t(r.get("ts")), "action": str(r.get("action", "")),
                    "said": str(r.get("said", "")), "self_view": str(r.get("self_view", "")),
                    "why": str(r.get("why", "")), "anchor": str(r.get("anchor", ""))})
    return out


def build_recon() -> list[dict]:
    dec = read_jsonl("decisions.jsonl")
    aud = read_jsonl("shihai_audit.jsonl")
    th = read_jsonl("thought_trace.jsonl")
    fe = read_jsonl("fire_eval.jsonl")
    by = defaultdict(lambda: Counter())
    for r in dec:
        by[str(r.get("ts_text", ""))[:10]]["dec"] += 1
    for r in aud:
        by[ts2t(r.get("ts"), "%Y-%m-%d")]["aud"] += 1
    for r in th:
        if r.get("kind") == "llm":
            by[str(r.get("t", ""))[:10]]["th"] += 1
    for r in fe:
        by[ts2t(r.get("ts"), "%Y-%m-%d")]["fe"] += 1
    days = sorted(by)
    today = datetime.now().date()
    span = [(today - timedelta(days=i)).isoformat() for i in range(13, -1, -1)]
    out = []
    for d in span:
        c = by.get(d, Counter())
        out.append({"day": d, "dec": c.get("dec", 0), "aud": c.get("aud", 0),
                    "th": c.get("th", 0), "fe": c.get("fe", 0)})
    return out


def build_q() -> dict:
    st = read_json("mind_state.json") or {}
    q = st.get("q_table") or {}
    resets = read_jsonl("q_reset_log.jsonl")
    return {"cur": {k: round(float(v), 3) for k, v in q.items() if isinstance(v, (int, float))},
            "resets": resets[-20:]}


def build_gate() -> list[dict]:
    rows = read_jsonl("feed_gate.jsonl")
    # ok 是账本字段：True = 这条能发到空间。手机端读的是 pass，
    # 所以两个键都给，别让同一份判定在两处读出相反的意思。
    return [{"t": ts2t(r.get("ts")), "ok": bool(r.get("ok")),
             "pass": bool(r.get("ok")),
             "reason": str(r.get("reason", "")), "text": str(r.get("text", "")),
             "speaker": str(r.get("speaker", ""))} for r in rows[-20:]]


def build_kpi(funnel, thoughts, recon) -> list[dict]:
    today = datetime.now().strftime("%Y-%m-%d")
    t_today = [x for x in thoughts if x["t"].startswith(today)]
    spoken = sum(1 for x in t_today if x["fate"] == "说出口")
    silence = sum(1 for x in t_today if x["fate"] == "选择沉默")
    gated = sum(1 for x in t_today if x["gated"])
    r_today = next((r for r in recon if r["day"] == today), {"dec": 0, "aud": 0})
    return [
        {"k": "今日念头", "v": len(t_today), "s": "LLM 生成次数（含被拦）"},
        {"k": "今日外发", "v": spoken, "s": "念头落地成话/产物"},
        {"k": "今日沉默", "v": silence, "s": "她自己选的没说"},
        {"k": "隐私闸拦截", "v": gated, "s": "说说被内容闸挡下"},
        {"k": "u / θ", "v": f"{funnel['u']:.2f}/{funnel['thr']:.2f}",
         "s": f"差 {funnel['gap']:+.3f}"},
        {"k": "今日两本账", "v": f"{r_today['dec']}/{r_today['aud']}",
         "s": "decisions / audit 行数"},
    ]


# ---------------------------------------------------------------- HTML
HTML = r"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>识海 · 审计看板</title>
<style>
:root{--bg:#0c1117;--card:#151d26;--line:#22303c;--tx:#d7e2ea;--dim:#7d8d9b;--acc:#4ea1ff;
--ok:#4fd08a;--warn:#f2b544;--bad:#f2645a;}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--tx);font:14px/1.65 "Microsoft YaHei",system-ui,sans-serif}
.wrap{max-width:1180px;margin:0 auto;padding:26px 20px 60px}
h1{font-size:20px;margin:0 0 4px;font-weight:600;letter-spacing:.5px}
.sub{color:var(--dim);font-size:12.5px;margin-bottom:18px}
.kpis{display:grid;grid-template-columns:repeat(6,1fr);gap:10px;margin-bottom:22px}
.kpi{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:12px 14px}
.kpi .k{color:var(--dim);font-size:12px}
.kpi .v{font-size:22px;font-weight:600;margin:2px 0 2px;font-variant-numeric:tabular-nums}
.kpi .s{color:var(--dim);font-size:11.5px}
section{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:16px 18px;margin-bottom:16px}
h2{font-size:15px;margin:0 0 3px;font-weight:600}
.hint{color:var(--dim);font-size:12px;margin:0 0 14px}
.badge{display:inline-block;padding:1px 8px;border-radius:20px;font-size:11.5px;border:1px solid var(--line);color:var(--dim);margin-right:6px}
.b-ok{color:var(--ok);border-color:#2b5f45}.b-warn{color:var(--warn);border-color:#5b4720}
.b-bad{color:var(--bad);border-color:#6b2f2a}.b-acc{color:var(--acc);border-color:#28486b}
.th{display:flex;gap:12px;padding:11px 0;border-top:1px dashed var(--line)}
.th:first-of-type{border-top:0}
.th .meta{min-width:132px;color:var(--dim);font-size:12px}
.th .body{flex:1;min-width:0}
.th .out{color:var(--tx);word-break:break-word}
.th .out.empty{color:var(--bad)}
details{margin-top:7px}
summary{cursor:pointer;color:var(--acc);font-size:12px;outline:none}
pre{white-space:pre-wrap;word-break:break-word;background:#0f151c;border:1px solid var(--line);
border-radius:8px;padding:10px;font-size:12px;color:#c3d0da;max-height:340px;overflow:auto}
.fbar{display:flex;align-items:center;gap:10px;margin:7px 0}
.fbar .name{width:104px;color:var(--dim);font-size:12.5px}
.fbar .track{flex:1;background:#0f151c;border:1px solid var(--line);border-radius:6px;height:22px;position:relative}
.fbar .fill{height:100%;border-radius:5px;background:linear-gradient(90deg,#2a6bb0,#4ea1ff)}
.fbar .n{width:58px;text-align:right;font-variant-numeric:tabular-nums;font-size:13px}
.fbar .note{width:210px;color:var(--dim);font-size:11.5px}
.grid{overflow-x:auto}
.grid table{border-collapse:collapse;font-size:11.5px}
.grid th{color:var(--dim);font-weight:400;padding:3px 0;text-align:center}
.grid td{width:34px;height:26px;border:1px solid #1a232c;text-align:center;vertical-align:middle;position:relative}
.course{background:#1d3350}.night{background:#12161b}.ev{background:#1f4a37;color:var(--ok);font-weight:600}
.ev2{background:#2b3a52;color:var(--acc);font-weight:600}
.legend{color:var(--dim);font-size:11.5px;margin-top:8px}
.heat td{width:26px;height:26px;border:1px solid #1a232c}
.heat .on{background:#2c6a4c}.heat .dup{background:#7a2f28;color:#ffd9d5}
.two{display:grid;grid-template-columns:1fr 1fr;gap:12px}
.pane{background:#0f151c;border:1px solid var(--line);border-radius:8px;padding:10px 12px}
.pane .h{color:var(--dim);font-size:11.5px;margin-bottom:6px}
.recon td{padding:5px 10px;border-top:1px solid #1a232c;font-variant-numeric:tabular-nums}
.miss{color:var(--bad);font-weight:600}
.zero{color:#3f4c58}
.q{display:flex;flex-wrap:wrap;gap:8px}
.q span{background:#0f151c;border:1px solid var(--line);border-radius:8px;padding:5px 10px;font-size:12px;
font-variant-numeric:tabular-nums}
.kinds{color:var(--dim);font-size:12px}
.empty{color:var(--dim);padding:14px 0}
</style></head><body><div class="wrap">
<h1>识海 · 审计看板</h1>
<div class="sub">生成 __GEN__ ｜ 数据源 data/plugin_data/shihai/*.jsonl ｜ 每格都能回溯到一行日志</div>
<div class="kpis" id="kpis"></div>
<section><h2>1. 念头流：每次 LLM 的输入与输出</h2>
<p class="hint">一行 = 一次生成。不管最后被重写、被隐私闸拦下、还是选择沉默，都在这。点「看输入」能展开当时喂给她的 system 全文。</p>
<div id="thoughts"></div></section>
<section><h2>2. 开口漏斗：她评估了多少次，真开口多少次</h2>
<p class="hint">数据源 fire_eval.jsonl（每次开火判定一行）＋ decisions.jsonl（说/不说）。</p>
<div id="funnel"></div></section>
<section><h2>3. 日常格栅：她的活动落在什么时间</h2>
<p class="hint">24 小时 × 最近 8 天。蓝色=课表时段，灰=23:30 后安静带，绿=自主产出，亮蓝=主动外发。</p>
<div class="grid" id="grid"></div><div class="legend">课表窗口按 schedule.json 的 weekday/周次/单双周算，不是写死的。</div></section>
<section><h2>4. 题材热力：近 30 次产物都在写什么</h2>
<p class="hint">红格＝同一题材出现过 2 次以上，一眼能看出「又画橘猫」「又唱晴天」。</p>
<div class="grid" id="heat"></div><div class="legend" id="heatlg"></div></section>
<section><h2>5. SNF 双栏：她说的 vs 当时给她的由头</h2>
<p class="hint">左＝她真正说出去的文本，右＝系统给她的 self_view / why / 锚点。判定留给人做，这里只并排。</p>
<div id="snf"></div></section>
<section><h2>6. 三本账对账：decisions / audit / 念头</h2>
<p class="hint">按日横排，0 或缺失标红——断流的那几天会直接跳出来。</p>
<div id="recon"></div></section>
<section><h2>7. Q 表与隐私闸</h2>
<p class="hint">Q 复位写的是实际域上界 0.2（0.3 会被 clamp），归因在 q_reset_log.jsonl。</p>
<div class="q" id="qtab"></div><div id="qlog" style="margin-top:12px"></div><div id="gate" style="margin-top:12px"></div></section>
</div>
<script>
const D = /*__DATA__*/{};
function esc(s){return String(s==null?"":s).replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;")}
function kpis(){const el=document.getElementById("kpis");
 el.innerHTML=D.kpi.map(k=>`<div class="kpi"><div class="k">${esc(k.k)}</div><div class="v">${esc(k.v)}</div><div class="s">${esc(k.s)}</div></div>`).join("");}
function fateBadge(t){
 const cls = t.fate==="说出口"?"b-ok":(t.fate==="选择沉默"?"b-warn":(t.fate==="失败"?"b-bad":"b-acc"));
 let h = t.fate?`<span class="badge ${cls}">${esc(t.fate)}</span>`:"";
 if(t.gated) h+=`<span class="badge b-bad">隐私闸</span>`;
 if(t.rewritten) h+=`<span class="badge b-warn">打回重写</span>`;
 if(t.err) h+=`<span class="badge b-bad">异常</span>`;
 return h;
}
function thoughts(){
 const el=document.getElementById("thoughts");
 if(!D.thoughts.length){el.innerHTML='<div class="empty">还没有念头记录。重启后她第一次生成就会写进来。</div>';return}
 el.innerHTML=D.thoughts.slice().reverse().map(t=>`
 <div class="th">
  <div class="meta">${esc(t.t)}<br>${esc(t.caller||"-")}<br>第${t.attempt}遍 · ${t.dur}ms</div>
  <div class="body">
   <div>${fateBadge(t)}<span class="badge">${esc(t.action)}</span>
   <span class="badge">in ${t.sys_n}字</span><span class="badge">out ${t.out_n}字</span></div>
   <div class="out ${t.output?"":"empty"}">${t.output?esc(t.output).slice(0,260):"（空输出）"}</div>
   ${t.fate_detail?`<div class="hint">结局：${esc(t.fate_detail).slice(0,160)}</div>`:""}
   <details><summary>看输入（system ${t.sys_n} 字）</summary><pre>${esc(t.system)}</pre></details>
   ${t.err?`<details><summary>异常</summary><pre>${esc(t.err)}</pre></details>`:""}
  </div></div>`).join("");}
function funnel(){
 const el=document.getElementById("funnel"),f=D.funnel;
 if(!f.total){
   el.innerHTML=`<div class="empty">fire_eval.jsonl 还没产生（重启后第一次 tick 才写）。
   当前只能看账本口径：decisions 里 speak ${f.dec_speak} 条 / hold ${f.dec_hold} 条，
   urge=${f.u.toFixed(3)}，阈值=${f.thr.toFixed(2)}，差 ${f.gap>0?f.gap.toFixed(3):f.gap.toFixed(3)}。</div>`;
   return}
 const max=f.total||1;
 el.innerHTML=f.layers.map(l=>`<div class="fbar">
  <div class="name">${esc(l.name)}</div>
  <div class="track"><div class="fill" style="width:${Math.max(2,(l.n/max)*100)}%"></div></div>
  <div class="n">${l.n}</div><div class="note">${esc(l.note)}</div></div>`).join("")
 +`<div class="kinds" style="margin-top:10px">五态明细：${Object.entries(f.kinds).map(([k,v])=>esc(k)+" "+v).join(" ／ ")}
 ｜ 账本口径 speak ${f.dec_speak} / hold ${f.dec_hold} ｜ u ${f.u.toFixed(3)} / θ ${f.thr.toFixed(2)} / 差 ${f.gap.toFixed(3)}</div>`;}
function grid(){
 const g=D.grid,el=document.getElementById("grid");
 const hours=Array.from({length:24},(_,i)=>i);
 let html='<table><thead><tr><th></th>'+hours.map(h=>`<th>${h}</th>`).join("")+'</tr></thead><tbody>';
 g.days.forEach(d=>{
  html+=`<tr><td style="width:74px;color:#7d8d9b">${esc(d.slice(5))}</td>`;
  for(const h of hours){
   let cls="",sym="";
   if(g.courses.some(c=>c.day===d&&h+0.5>=c.from&&h+0.5<c.to)){cls="course";}
   if(h>=23||h<6){cls=cls||"night";}
   const evs=g.events.filter(e=>e.day===d&&Math.floor(e.at)===h);
   if(evs.length){cls=evs.some(e=>e.kind==="外发")?"ev":"ev2";sym=evs.length>1?evs.length:"";}
   const lab=g.courses.find(c=>c.day===d&&h+0.5>=c.from&&h+0.5<c.to);
   html+=`<td class="${cls}" title="${esc(lab?lab.label+" 上课":(evs.map(e=>e.kind+" "+e.label+" "+e.text).join(" / ")))}">${sym||(lab?esc(lab.label.charAt(0)):"")}</td>`;
  }
  html+='</tr>';});
 html+='</tbody></table>';el.innerHTML=html;}
function heat(){
 const h=D.heat,el=document.getElementById("heat");
 if(!h.n){el.innerHTML='<div class="empty">recent_artifacts.json 和 audit 里都还没有产物（说说/画/歌）。</div>';document.getElementById("heatlg").textContent="";return}
 let head='<table class="heat"><thead><tr><th></th>'+h.themes.map(t=>`<th>${esc(t)}</th>`).join("")+'</tr></thead><tbody>';
 const rows=h.rows.slice().reverse();
 rows.forEach((r,i)=>{
  head+=`<tr><td style="color:#7d8d9b;padding-right:8px">${esc(r.t||("第"+(i+1)+"条"))}</td>`;
  h.themes.forEach(t=>{
   const on=r.theme===t;
   const dup=on&&(h.dup[t]>=2);
   head+=`<td class="${dup?"dup":(on?"on":"")}" title="${esc(r.kind+' '+r.text)}">${on?"●":""}</td>`;});
  head+='</tr>';});
 head+='</tbody></table>';el.innerHTML=head;
 document.getElementById("heatlg").textContent="重复题材："+(Object.keys(h.dup).length?Object.entries(h.dup).map(([k,v])=>k+"×"+v).join("、"):"无");
}
function snf(){
 const el=document.getElementById("snf");
 if(!D.snf.length){el.innerHTML='<div class="empty">snf_samples.jsonl 还没样本（下一次自主产出会写）。</div>';return}
 el.innerHTML=D.snf.slice().reverse().map(r=>`<div style="border-top:1px dashed #22303c;padding:10px 0">
  <div class="hint">${esc(r.t)} ｜ ${esc(r.action)}</div>
  <div class="two">
   <div class="pane"><div class="h">她说的</div>${esc(r.said)}</div>
   <div class="pane"><div class="h">当时给她的由头</div>
    ${r.self_view?esc(r.self_view)+"<br>":""}${r.why?"why："+esc(r.why)+"<br>":""}${r.anchor?"锚点："+esc(r.anchor):""}</div>
  </div></div>`).join("");}
function recon(){
 const el=document.getElementById("recon");
 let html='<table class="recon" style="width:100%"><thead><tr><th style="text-align:left">日期</th><th>decisions</th><th>audit</th><th>念头</th><th>开火评估</th><th>状态</th></tr></thead><tbody>';
 D.recon.forEach(r=>{
  const bad=(r.dec===0&&r.aud===0)?"miss":"zero";
  html+=`<tr><td>${esc(r.day)}</td>
   <td class="${r.dec?"":"zero"}">${r.dec}</td>
   <td class="${r.aud?"":"zero"}">${r.aud}</td>
   <td class="${r.th?"":"zero"}">${r.th}</td>
   <td class="${r.fe?"":"zero"}">${r.fe}</td>
   <td class="${bad}">${bad==="miss"?"整天无账":"有账"}</td></tr>`;});
 html+='</tbody></table>';el.innerHTML=html;}
function qtab(){
 const q=D.q,el=document.getElementById("qtab");
 el.innerHTML=Object.entries(q.cur).map(([k,v])=>`<span>${esc(k)} <b>${v.toFixed(3)}</b></span>`).join("");
 const lg=document.getElementById("qlog");
 lg.innerHTML=q.resets.length?('<div class="hint">复位记录</div>'+q.resets.map(r=>
 `<div class="hint">${esc(r.t)} ｜ ${esc(r.key)}：${r.before} → ${r.after}（请求 ${r.requested}${r.clamped?"，被域钳回":""}）｜${esc(r.reset_reason||"")}</div>`).join(""))
 :'<div class="empty">还没有复位记录</div>';
 const g=document.getElementById("gate");
 g.innerHTML=D.gate.length?('<div class="hint">隐私闸判定</div>'+D.gate.map(r=>
 `<div class="hint">${esc(r.t)} ｜ ${r.ok?"<span style='color:#4fd08a'>放行</span>":"<span style='color:#f2645a'>拦下</span>"} ｜ ${esc(r.reason)} ｜ ${esc(r.text)}</div>`).join(""))
 :'<div class="empty">还没有隐私闸判定</div>';}
kpis();thoughts();funnel();grid();heat();snf();recon();qtab();
</script></body></html>
"""


def build_payload(compact: bool = False) -> dict:
    """一次把所有账本聚成看板数据。compact=True 给手机端：砍条数、裁长文。
"""
    thoughts = build_thoughts()
    funnel_d = build_funnel()
    recon = build_recon()
    if compact:
        thoughts = thoughts[-40:]
        for t in thoughts:
            if len(t["system"]) > 1200:
                t["system"] = t["system"][:1200] + "…（已截断）"
            if len(t["output"]) > 300:
                t["output"] = t["output"][:300]
        recon = recon[-7:]
    payload = {
        "kpi": build_kpi(funnel_d, thoughts, recon),
        "thoughts": thoughts,
        "funnel": funnel_d,
        "grid": build_grid(),
        "heat": build_heat(),
        "snf": build_snf()[-15:] if compact else build_snf(),
        "recon": recon,
        "q": build_q(),
        "gate": build_gate(),
        "compact": compact,
    }
    return payload


def main() -> int:
    argv = sys.argv[1:]
    out = os.path.join(ROOT, "docs", "审计看板.html")
    if "--out" in argv:
        i = argv.index("--out")
        if i + 1 < len(argv):
            out = argv[i + 1]
    payload = build_payload(compact=False)
    html = HTML.replace("__GEN__", datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    html = html.replace("/*__DATA__*/{}", json.dumps(payload, ensure_ascii=False))
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        f.write(html)
    print(f"已生成 {out}（{os.path.getsize(out)/1024:.0f} KB）")
    print(f"念头 {len(payload['thoughts'])} 条，开火评估 {funnel_d['total']} 行，"
          f"格栅事件 {len(payload['grid']['events'])} 个，SNF {len(payload['snf'])} 条")
    if "--open" in argv:
        os.startfile(out)  # noqa: S606 - 只是本地打开
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
