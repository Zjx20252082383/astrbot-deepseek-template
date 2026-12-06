# -*- coding: utf-8 -*-
"""按 request_type 分层统计**真实 token**（数据源：[cache-diag]）。

为什么换口径（重要）：
  1) [diag] 只在一轮的第一步打印（同一 turn 里 req 被复用、`_diag_done` 已置位），
     所以**工具续轮请求根本不进 [diag]**，用 [diag] 数请求数会漏掉续轮。
  2) [diag] 打的是字符数（还含裁剪前/截断前的量），只能当上界。
  3) [cache-diag] 来自响应侧，带 provider 返回的**真实** in_other / in_cached / out，
     而且每次 LLM 调用都会打一条——续轮也覆盖。所以 token 口径以它为准。

request_type 归类（全部用客观信号，不按时间猜）：
  - cron      ：[diag] 的 sid_kind=cron（数字型会话，定时/后台任务）
  - tool_loop ：同一个 seq 出现第 2 条及以后的响应（同一 turn 的工具续轮）
  - first     ：本轮是会话首条（[diag] 的 ctx_msgs==0）
  - continue  ：其余真人新消息

  · 「真实成本」按百炼 deepseek-v4.1-flash 实际单价折算（元/百万 token，忙时）：
      未命中输入 2.0、缓存命中输入 **0.04（即输入价的 2%，不是 20%）**、输出 8.0。
      早前版本误按 20% 折算，导致「缓存价值」被高估 10 倍。

用法：python scripts/analyze_token_usage.py
"""
import re
import statistics as st
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LOG = ROOT / "data" / "logs" / "astrbot.log"

# 缓存命中输入的折算系数：百炼 deepseek-v4.1-flash 实际单价 0.04/2.0 = 2%（不是 20%）。
# 这个数字直接决定「省 token」与「保缓存」两条路线的相对价值，别写错。
CACHE_RATIO = 0.02

CD = re.compile(
    r"\[cache-diag\] boot=(\S+) seq=(\d+) ctxh=(\S+) ctxprev=(\S*) ctx_msgs=(\d+) "
    r"in_other=(\d+) in_cached=(\d+) out=(\d+) hit=(\d+(?:\.\d+)?)%")
DG = re.compile(
    r"\[diag\] ts=(\S+ \S+) sid=(\S+).*?boot=(\d+) seq=(\d+).*?ctx_msgs=(\d+) ctx_chars=(\d+).*?"
    r"tool_n=(\d+) tool_chars=(\d+).*?last_role=([a-z_]+) sid_kind=([a-z]+)")
DG_OLD = re.compile(
    r"\[diag\] ts=(\S+ \S+) sid=(\S+).*?boot=(\d+) seq=(\d+).*?sys_chars=(\d+) ctx_msgs=(\d+) "
    r"ctx_chars=(\d+) tool_n=(\d+) tool_chars=(\d+)")


def load(since: str = ""):
    turns = {}          # (boot,seq) -> turn meta（来自 [diag]）
    calls = []          # 每次 LLM 调用的真实 token（来自 [cache-diag]）
    for line in LOG.read_text(encoding="utf-8", errors="replace").splitlines():
        if since and line[:20] >= "[%s" % since:
            pass
        elif since:
            continue
        m = DG.search(line)
        if m:
            turns[(m.group(3), m.group(4))] = dict(
                sid=m.group(2), ctx_msgs=int(m.group(5)),
                last_role=m.group(9), sid_kind=m.group(10))
            continue
        m = DG_OLD.search(line)
        if m:
            turns.setdefault((m.group(3), m.group(4)),
                             dict(sid=m.group(2), ctx_msgs=int(m.group(6)),
                                  last_role="unknown", sid_kind="unknown"))
            continue
        m = CD.search(line)
        if m:
            calls.append(dict(boot=m.group(1), seq=m.group(2), ctx_msgs=int(m.group(5)),
                              in_other=int(m.group(6)), in_cached=int(m.group(7)),
                              out=int(m.group(8)), hit=float(m.group(9)))
                          )

    # 同一 (boot,seq) 的第 2..n 条 = 工具续轮（seq 相同 = 同一个 turn）。
    # seq 是进程内计数，跨重启会重复，所以必须带上 boot 一起做键。
    seen = {}
    for c in calls:
        k = (c["boot"], c["seq"])
        seen[k] = seen.get(k, 0) + 1
        c["step"] = seen[k]
        t = turns.get(k, {})
        kind = t.get("sid_kind", "unknown")
        if kind == "cron":
            c["rtype"] = "cron"
        elif c["step"] > 1:
            c["rtype"] = "tool_loop"
        elif c["ctx_msgs"] <= 0:
            c["rtype"] = "first"
        elif kind == "unknown":
            c["rtype"] = "unknown"
        else:
            c["rtype"] = "continue"
    return turns, calls


def main():
    turns, calls = load()
    if not calls:
        print("没有 [cache-diag] 可用数据")
        return
    n = len(calls)
    print(f"真实 LLM 调用数 = {n}（来自 [cache-diag]，含工具续轮）")
    print(f"用户 turn 数   = {len(turns)}（来自 [diag]，每轮只打一次）\n")

    tot_in = [c["in_other"] + c["in_cached"] for c in calls]
    eff = [c["in_other"] + CACHE_RATIO * c["in_cached"] for c in calls]
    print(f"输入 token   mean={st.mean(tot_in):8.0f}  p50={sorted(tot_in)[n//2]:8.0f}  max={max(tot_in):8.0f}")
    print(f"  其中未命中 mean={st.mean([c['in_other'] for c in calls]):8.0f}")
    print(f"  其中命中   mean={st.mean([c['in_cached'] for c in calls]):8.0f}")
    print(f"输出 token   mean={st.mean([c['out'] for c in calls]):8.0f}")
    print(f"缓存命中率   mean={st.mean([c['hit'] for c in calls]):.1f}%")
    print(f"真实成本(折算) mean={st.mean(eff):8.0f} token（未命中原价 + 命中 ×2%）\n")

    print("按 request_type 分层")
    groups = {}
    for c in calls:
        groups.setdefault(c["rtype"], []).append(c)
    for name in ("first", "continue", "tool_loop", "cron", "unknown"):
        g = groups.get(name)
        if not g:
            continue
        ti = [x["in_other"] + x["in_cached"] for x in g]
        ef = [x["in_other"] + CACHE_RATIO * x["in_cached"] for x in g]
        print(f"  {name:9} n={len(g):3} ({len(g)/n*100:4.1f}%)  "
              f"mean_input={st.mean(ti):7.0f}  mean_other={st.mean([x['in_other'] for x in g]):6.0f}  "
              f"hit={st.mean([x['hit'] for x in g]):5.1f}%  mean_cost={st.mean(ef):6.0f}")

    print("\n日耗口径（禁止「总请求数 × 单一均值」）")
    print("  正确做法：Σ(各类型真实均值 × 该类型真实次数)，下面按本次样本给出系数：")
    for name, g in groups.items():
        ti = sum(x["in_other"] + x["in_cached"] for x in g)
        print(f"    {name:9} ×{len(g):3} 次 = {ti:7.0f} token（未折算）")


if __name__ == "__main__":
    main()
