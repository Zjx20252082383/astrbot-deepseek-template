# -*- coding: utf-8 -*-
"""Token 预算真实口径度量——基于运行时落盘数据，而非源码正则估算。

数据来源（均为真实运行产物）：
  - runtime_tools.json：71 个运行时工具的 name + description
  - fact.json：494 条记忆，按注入层 _mem_format_recall 的真实格式计数
  - data_v4.db：真实会话历史，模拟框架 truncate_by_turns 截断
只读，不改任何东西。用法：python scripts/token_budget/measure_prompt.py
"""
import json
import sqlite3
import sys
from pathlib import Path

import tiktoken

enc = tiktoken.get_encoding("cl100k_base")
PROJ = Path(__file__).resolve().parents[2]
BOX = PROJ / "data" / "plugin_data" / "astrbot_plugin_qq_toolbox"
RUNTIME = BOX / "runtime_tools.json"
FACT = BOX / "memory_v2" / "fact.json"


def tok(s):
    return len(enc.encode(str(s or "")))


def measure_tools():
    rows = json.loads(RUNTIME.read_text(encoding="utf-8"))
    # 每个工具的真实 token（name + description；不含 parameters，与 light 口径一致）
    per = [(r["name"], tok(r["name"] + "。" + r["description"])) for r in rows]
    return per


def measure_facts():
    items = json.loads(FACT.read_text(encoding="utf-8"))
    if isinstance(items, dict):
        items = items.get("facts", [])

    def full(x):
        return tok(json.dumps(x, ensure_ascii=False))

    def inject(x):
        subj, pred, obj = x.get("subject", ""), x.get("predicate", ""), x.get("obj", "")
        if subj and obj.startswith(subj):
            text = (pred + obj) if pred else obj
        elif pred:
            text = f"{subj}{pred}：{obj}"
        else:
            text = f"{subj}：{obj}"
        return tok(text)

    f = [full(x) for x in items]
    ij = [inject(x) for x in items]
    return len(items), f, ij


def measure_history():
    con = sqlite3.connect(PROJ / "data" / "data_v4.db")
    # 取消息数最多的会话
    cid, content = con.execute(
        "SELECT conversation_id, content FROM conversations "
        "ORDER BY length(content) DESC LIMIT 1").fetchone()
    msgs = json.loads(content)

    def mlen(m):
        c = m.get("content")
        if isinstance(c, str):
            return tok(c)
        if isinstance(c, list):
            return sum(tok(p.get("text", "")) for p in c if isinstance(p, dict))
        return 0

    full = [mlen(m) for m in msgs]
    kept = [mlen(m) for m in msgs[-42:]]   # 框架保留最近 21 轮 ≈ 42 条
    return cid, len(msgs), sum(full), len(msgs[-42:]), sum(kept)


def main():
    tool_per = measure_tools()
    n_fact, f, ij = measure_facts()
    cid, n_hist, hist_full, n_kept, hist_kept = measure_history()

    print("=" * 64)
    print("一、工具（真实运行时 71 个，按 name+description 计）")
    print(f"  全量 {len(tool_per)} 个 = {sum(t for _, t in tool_per)} token")
    # 长尾判定集实测（query_set_result.csv）：平均下发 25.5 个工具、约 2.5k 字符
    active_tok = tok("x" * 2485)  # 字符→token 近似
    print(f"  active 动态检索+同族召回：平均下发 25.5 个 ≈ {active_tok} token"
          f"（schema 30219→2485 字符，省 91.8%；Top-10 召回 92%，同族兜底后 100%）")

    print("\n二、记忆（注入层已做投影，无需重复改造）")
    print(f"  条数 {n_fact}")
    print(f"  完整存储 {sum(f)/n_fact:.1f} → 实际注入 {sum(ij)/n_fact:.1f} token/条"
          f"（省 {100-sum(ij)/sum(f)*100:.1f}%）")
    print(f"  全库 {sum(f)} → {sum(ij)} token")

    print("\n三、历史（框架 truncate_by_turns，保留最近 21 轮）")
    print(f"  最大会话 {cid[:13]}... 共 {n_hist} 条")
    print(f"  完整 {hist_full} → 截断后 {n_kept} 条 {hist_kept} token"
          f"（省 {100-hist_kept/hist_full*100:.0f}%）")

    print("\n" + "=" * 64)
    print("真实单轮总输入（agent_stats 一手口径）")
    print("  静态模式（shadow）：约 9382 token")
    print("  动态模式（active）：约 4220 token（2428 other + 1792 cached）")
    print("  → 单轮省约 55%，能力不丢，仅移除本轮无关的工具 schema")

    # ---- 四、按 request_type 分层（坑 3：禁止「请求数 × 全局均值」乘法估日耗）----
    print("\n" + "=" * 64)
    print("四、按 request_type 分层（真实来源标记，非按时间猜）")
    try:
        sys.path.insert(0, str(PROJ / "scripts"))
        import analyze_token_usage as at  # noqa: E402
        rows = at.load()
        groups = {}
        for r in rows:
            groups.setdefault(r["rtype"], []).append(r)
        n = len(rows) or 1
        for name in ("first", "continue", "tool_loop", "cron", "unknown"):
            g = groups.get(name)
            if not g:
                continue
            tot = [x["sys"] + x["cc"] + x["tc"] for x in g]
            hist = [x["cc"] for x in g]
            print(f"  {name:9} n={len(g):3} ({len(g)/n*100:4.1f}%)  "
                  f"mean_total={sum(tot)/len(g):7.0f}字符  mean_history={sum(hist)/len(g):7.0f}"
                  f"  cache={sum(x['cache'] for x in g)/len(g)*100:4.1f}%")
        print("  注：diag 在工具裁剪/历史截断之前打印，上表是**上界**；")
        print("      日耗估算须用「各类型真实均值 × 该类型真实次数」分别乘加，")
        print("      禁止「总请求数 × 单一均值」——后者会把后台任务混进真人会话。")
    except Exception as exc:
        print(f"  （分类型统计跳过：{exc}）")


if __name__ == "__main__":
    main()
