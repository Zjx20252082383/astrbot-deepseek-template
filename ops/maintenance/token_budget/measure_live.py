# -*- coding: utf-8 -*-
"""实测单轮 Token 构成（清理后对照用）。

用法：
  python measure_live.py             # 分析当前会话历史（data_v4.db）
  python measure_live.py --log       # 抓 astrbot.log 里最近的 [diag] 逐轮统计
  python measure_live.py --both
  python measure_live.py --log -n 12

估算口径（2026-11-16 修正）：
  旧版对所有"工具 schema"统一按 0.28 token/字符，而工具 schema 实际是
  「英文 JSON 结构 + 中文 description」的混合体，中文部分密度接近 0.75。
  结果是工具被严重低估——这正是「1,700 字符差只换来 0.55% token 差」那个
  假象的根因。现在改为按 [diag]/[toolrag] 里新报的中文类字符数分算：
      中文类字符(汉字+中文标点+全角) × CN_CHAR  +  其余 × EN_CHAR
"""
from __future__ import annotations

import ast
import json
import re
import sqlite3
import sys
from pathlib import Path

ROOT = Path(r"E:\Users\zjx\Desktop\deepseek接QQ小号")
DB = ROOT / "data" / "data_v4.db"
LOG = ROOT / "data" / "logs" / "astrbot.log"

try:
    import tiktoken
    ENC = tiktoken.get_encoding("cl100k_base")
except Exception as e:  # noqa: BLE001
    print("tiktoken 不可用：", e)
    ENC = None


def toks(s: str) -> int:
    if ENC is None:
        return len(s) // 2
    return len(ENC.encode(str(s)))


def parse_blocks(s):
    if isinstance(s, list):
        return s
    try:
        return json.loads(s)
    except Exception:
        pass
    try:
        return ast.literal_eval(s)
    except Exception:
        return None


def plain_text(msg) -> str:
    """一条消息里所有 text 块拼起来；think 块单独标注出来。"""
    blocks = parse_blocks(msg.get("content"))
    if not isinstance(blocks, list):
        return str(msg.get("content") or "")
    parts = []
    for b in blocks:
        if not isinstance(b, dict):
            continue
        if b.get("type") == "text":
            parts.append(str(b.get("text") or ""))
        elif b.get("type") == "think":
            parts.append("[think]" + str(b.get("think") or ""))
    return "\n".join(parts)


def scan_history(sid: str = "", top: int = 3):
    con = sqlite3.connect(DB)
    cur = con.cursor()
    if sid:
        cur.execute("SELECT user_id, content, updated_at FROM conversations WHERE user_id=? ORDER BY updated_at DESC", (sid,))
    else:
        cur.execute("SELECT user_id, content, updated_at FROM conversations ORDER BY updated_at DESC")
    rows = cur.fetchall()
    con.close()
    print("=" * 78)
    print("当前会话历史（data_v4.db 清理后快照）")
    print("=" * 78)
    for cid, content, updated in rows[:top]:
        blocks = parse_blocks(content)
        if not isinstance(blocks, list) or not blocks:
            print(f"\n{cid[:8]} 更新={updated}：空/不可解析")
            continue
        total_chars = 0
        total_tok = 0
        by_role: dict[str, list[int]] = {}
        think_tok = 0
        for m in blocks:
            t = plain_text(m)
            total_chars += len(t)
            n = toks(t)
            total_tok += n
            role = str(m.get("role") or "?")
            by_role.setdefault(role, [0, 0])
            by_role[role][0] += 1
            by_role[role][1] += n
            if "[think]" in t:
                think_tok += toks(t.split("[think]", 1)[1])
        print(f"\n{cid}")
        print(f"  更新={updated}")
        print(f"  消息 {len(blocks)} 条 | {total_chars:,} 字符 | ≈ {total_tok:,} token（tiktoken 实测）")
        for role, (cnt, tk) in by_role.items():
            print(f"    {role:10s} {cnt:3d} 条  ≈ {tk:6,} token")
        if think_tok:
            print(f"    ! 残留 think ≈ {think_tok:,} token（应为 0）")


DIAG_RE = re.compile(
    r"\[diag\] ts=(?P<ts>\S+ \S+) sid=(?P<sid>\S+)"
    r".*?sys_chars=(?P<sys>\d+)"
    r"(?: sys_cn=(?P<syscn>\d+))?"
    r".*?ctx_msgs=(?P<msgs>\d+)"
    r".*?ctx_chars=(?P<ctx>\d+)"
    r"(?: ctx_cn=(?P<ctxcn>\d+))?"
    r".*?tool_n=(?P<tn>\d+)"
    r".*?tool_chars=(?P<tc>\d+)"
    r"(?: tool_cn=(?P<tcn>\d+))?"
)

# [diag] 打在 Tool RAG 裁剪之前，它报的 tool_n/tool_chars 是「裁剪前」全量。
# 真正下发给模型的是 [toolrag] 这一行里的数字，必须用它覆盖。
TOOLRAG_RE = re.compile(
    r"\[toolrag\] 动态裁剪 \d+→(?P<tn>\d+)，schema \d+→(?P<tc>\d+)"
    r"(?:.*?cn=(?P<cn>\d+))?"
)
LINE_TS_RE = re.compile(r"^\[(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})\]")

# 系数（2026-11-16 用真实 usage 反推，不是拍的）：
#   08:09 full  轮：中文类 4,947 / 非中文 7,013 → 实测 8,149 token
#   08:25 light 轮：中文类 4,030 / 非中文 4,231 → 实测 6,061 token
# 联立解得 α≈1.10、β≈0.39，回代两轮误差均 < 1%。
# 旧的 0.75/0.28 是「凭经验拍的」，对含中文标点与 JSON 符号的文本严重低估。
CN_CHAR = 1.10
EN_CHAR = 0.39

# skills_like 实测：同一批工具下，light schema 约为 full 的 41.4%
# （19 个工具 8,714 → 3,605 字符）。用它可以先做一次「若切换会是多少」的预告。
LIGHT_RATIO = 0.414


def est(chars: int, cn: int) -> int:
    """字符数 + 其中中文类字符数 → token 估算。"""
    chars = int(chars or 0)
    cn = int(cn or 0)
    if cn > chars:
        cn = chars
    if cn < 0:
        cn = 0
    return int(cn * CN_CHAR + (chars - cn) * EN_CHAR)


def _secs(ts: str) -> int:
    """把 "2026-11-15 22:14:07" 变成秒数，用于把 diag 和 toolrag 配对。"""
    import datetime
    try:
        return int(datetime.datetime.strptime(ts, "%Y-%m-%d %H:%M:%S").timestamp())
    except Exception:
        return 0


def scan_log(limit: int = 8):
    if not LOG.exists():
        print("日志不存在:", LOG)
        return
    print("=" * 78)
    print(f"最近 {limit} 轮真实请求（[diag] 构成 + [toolrag] 实际下发工具数）")
    print("=" * 78)
    rows = []
    rags = []
    with open(LOG, encoding="utf-8", errors="ignore") as f:
        for line in f:
            tm = LINE_TS_RE.match(line)
            ts = tm.group(1) if tm else ""
            m = DIAG_RE.search(line)
            if m:
                g = m.groupdict()
                rows.append({
                    "ts": g["ts"], "sid": g["sid"],
                    "sys": int(g["sys"]), "syscn": int(g["syscn"] or 0),
                    "msgs": int(g["msgs"]),
                    "ctx": int(g["ctx"]), "ctxcn": int(g["ctxcn"] or 0),
                    "tn_diag": int(g["tn"]),
                    "tc_diag": int(g["tc"]), "tcn_diag": int(g["tcn"] or 0),
                    "tn": int(g["tn"]), "tc": int(g["tc"]), "tcn": int(g["tcn"] or 0),
                })
            r = TOOLRAG_RE.search(line)
            if r and ts:
                rags.append({"ts": ts, "sec": _secs(ts),
                             "tn": int(r.group("tn")), "tc": int(r.group("tc")),
                             "cn": int(r.group("cn") or 0)})
    if not rows:
        print("日志里还没有 [diag] 记录（说明这次没走到打点，或日志已轮转）")
        return
    # 用同一时刻（±3 秒内最近）的 toolrag 覆盖工具数
    for r in rows:
        sec = _secs(r["ts"])
        best = None
        for g in rags:
            d = abs(g["sec"] - sec)
            if d <= 3 and (best is None or d < best[0]):
                best = (d, g)
        if best:
            r["tn"] = best[1]["tn"]
            r["tc"] = best[1]["tc"]
            r["tcn"] = best[1]["cn"]

    hdr = f"{'时间':<20} {'系统':>6} {'历史':>8} {'工具':>8} {'合计':>9} {'≈token':>8} {'工具数':>5} {'工具中中文':>8}"
    print(hdr)
    print("-" * len(hdr))
    for r in rows[-limit:]:
        total = r["sys"] + r["ctx"] + r["tc"]
        e = est(r["sys"], r["syscn"]) + est(r["ctx"], r["ctxcn"]) + est(r["tc"], r["tcn"])
        mark = "" if r["tn"] == r["tn_diag"] else "*"
        print(f"{r['ts']:<20} {r['sys']:>6} {r['ctx']:>8} {r['tc']:>8} {total:>9,} {e:>8,} {r['tn']:>4}{mark} {r['tcn']:>8,}")

    last = rows[-1]
    total = last["sys"] + last["ctx"] + last["tc"]
    e_sys = est(last["sys"], last["syscn"])
    e_ctx = est(last["ctx"], last["ctxcn"])
    e_tc = est(last["tc"], last["tcn"])
    e = e_sys + e_ctx + e_tc
    print(f"\n最后一轮（{last['ts']}）：{total:,} 字符 ≈ {e:,} token")
    print(f"  分解：系统 {e_sys:,} | 历史 {e_ctx:,} | 工具 {e_tc:,}")
    print(f"  中文类字符占比：系统 {last['syscn']}/{last['sys']}"
          f"｜历史 {last['ctxcn']}/{last['ctx']}"
          f"｜工具 {last['tcn']}/{last['tc']}")
    print(f"  系数：中文类 {CN_CHAR:g} token/字符，其余 {EN_CHAR:g} token/字符")

    tc_l = int(last["tc"] * LIGHT_RATIO)
    tcn_l = int(last["tcn"] * LIGHT_RATIO)
    e_tc_l = est(tc_l, tcn_l)
    e_l = e_sys + e_ctx + e_tc_l
    print(f"\n  若 skills_like 生效（light≈full×{LIGHT_RATIO:.1%}）：")
    print(f"    工具 {tc_l:,} 字符 ≈ {e_tc_l:,} token，合计 ≈ {e_l:,} token（省 {e - e_l:,}）")

    if any(r["tn"] != r["tn_diag"] for r in rows[-limit:]):
        print("\n  * 该行工具数取自 [toolrag]（[diag] 报的是裁剪前全量）")
    if not any(r["syscn"] for r in rows[-limit:]):
        print("\n  ! 旧日志没有 sys_cn/ctx_cn/tool_cn 字段，中文按 0 计，估算会偏低。")
        print("    新代码重启后才开始带这些字段。")


def main():
    args = sys.argv[1:]
    sid = ""
    top = 3
    n = 8
    for i, a in enumerate(args):
        if a == "--sid" and i + 1 < len(args):
            sid = args[i + 1]
        elif a == "--top" and i + 1 < len(args):
            top = int(args[i + 1])
        elif a in ("--n", "-n") and i + 1 < len(args):
            n = int(args[i + 1])
    if "--log" in args:
        scan_log(n)
    elif "--both" in args:
        scan_history(sid, top)
        print()
        scan_log(n)
    else:
        scan_history(sid, top)


if __name__ == "__main__":
    main()
