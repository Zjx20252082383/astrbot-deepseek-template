# -*- coding: utf-8 -*-
"""长尾验证集评测：读 query_set.csv（40 个工具：真实高频 Top-20 + 长尾随机 20），
用运行时 tool_index.json 的向量复现 ToolRetriever 的混合打分，输出：
    - 每条的检索名次 / Top-10 是否命中
    - head / tail 两个分段的召回率（这才是「长尾召回」的诚实口径）
    - 生效可见率（常驻工具本来就一直在 prompt 里，命中与否不影响可见）

产物：scripts/token_budget/query_set_result.csv

用法：python scripts/token_budget/verify_tool_retrieval.py
"""
from __future__ import annotations

import csv
import importlib.util
import json
import math
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[2]
BOX = ROOT / "data" / "plugin_data" / "astrbot_plugin_qq_toolbox"
MODULES = ROOT / "data" / "plugins" / "astrbot_plugin_shihai_behavior" / "modules"
INDEX = BOX / "tool_index.json"
QS = Path(__file__).resolve().parent / "query_set.csv"
OUT = Path(__file__).resolve().parent / "query_set_result.csv"
MODEL = "text-embedding-v4"

# 直接加载运行时的工具族定义，避免两份逻辑漂移
_spec = importlib.util.spec_from_file_location("tool_families", MODULES / "tool_families.py")
families = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(families)

# 与 tool_retriever.RESIDENT_TOOLS 保持一致（常驻 = 永远在 prompt 内）
RESIDENT = {
    "send_message_to_user", "recall_transcript", "shihai_recall",
    "memory_remember", "get_weather_meme", "uapi_misc_weather",
}


def bailian() -> tuple[str, str]:
    cfg = json.loads((ROOT / "data" / "cmd_config.json").read_text(encoding="utf-8-sig"))
    src = next(s for s in cfg["provider_sources"] if s["id"] == "aliyun_bailian_source")
    return src["api_base"], src["key"][0]


def embed(base: str, key: str, texts: list[str]) -> list[list[float]]:
    out: list[list[float]] = []
    for i in range(0, len(texts), 10):
        chunk = texts[i:i + 10]
        r = requests.post(base + "/embeddings",
                          headers={"Authorization": f"Bearer {key}",
                                   "Content-Type": "application/json"},
                          json={"model": MODEL, "input": chunk if len(chunk) > 1 else chunk[0]},
                          timeout=60)
        if r.status_code != 200:
            raise RuntimeError(r.text[:200])
        out.extend(d["embedding"] for d in sorted(r.json()["data"], key=lambda d: d["index"]))
    return out


def cosine(a, b):
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


def bigrams(s: str) -> set[str]:
    s = "".join(ch for ch in s if not ch.isspace())
    if len(s) <= 1:
        return {s} if s else set()
    return {s[i:i + 2] for i in range(len(s) - 1)}


def lexical(q: str, text: str) -> float:
    gq, gt = bigrams(q), bigrams(text)
    if not gq or not gt:
        return 0.0
    return len(gq & gt) / len(gq | gt)


def main() -> None:
    rows = list(csv.DictReader(QS.read_text(encoding="utf-8-sig").splitlines()))
    base, key = bailian()
    index = json.loads(INDEX.read_text(encoding="utf-8"))
    names = list(index.keys())
    print(f"加载运行时索引 {len(names)} 个工具，评测 {len(rows)} 条 query...\n")
    qvecs = embed(base, key, [r["query"] for r in rows])

    results = []
    for row, qv in zip(rows, qvecs):
        expect = row["expected"]
        scored = sorted(
            ((0.75 * cosine(qv, index[n]["vec"]) + 0.25 * lexical(row["query"], index[n]["text"]), n)
             for n in names), reverse=True)
        top10 = [n for _, n in scored[:10]]
        keep = families.expand(top10)          # 与运行时一致：同族共同召回
        rank = next((i + 1 for i, (_, n) in enumerate(scored) if n == expect), None)
        resident = expect in RESIDENT
        hit = expect in keep
        results.append(dict(
            tool=expect, segment=row["segment"], query=row["query"],
            rank=rank or "", top10="1" if expect in top10 else "0",
            fam_hit="1" if hit else "0", resident="1" if resident else "0",
            visible="1" if (resident or hit) else "0",
            delivered_n=len(set(list(RESIDENT) + keep)),
        ))
        flag = "OK  " if hit else ("RES " if resident else "MISS")
        print(f"[{flag}] {row['segment']:4} {expect:24} 名次={rank or '-':>3} | {row['query'][:26]}")

    with OUT.open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(results[0].keys()))
        w.writeheader()
        w.writerows(results)

    print()
    for seg in ("head", "tail"):
        sub = [r for r in results if r["segment"] == seg]
        if not sub:
            continue
        raw = sum(1 for r in sub if r["top10"] == "1")
        fam = sum(1 for r in sub if r["fam_hit"] == "1")
        vis = sum(1 for r in sub if r["visible"] == "1")
        dn = sum(r["delivered_n"] for r in sub) / len(sub)
        print(f"{seg:5} n={len(sub):2}  Top-10 {raw}/{len(sub)}={raw/len(sub)*100:.0f}%"
              f"  +同族 {fam}/{len(sub)}={fam/len(sub)*100:.0f}%"
              f"  生效可见 {vis}/{len(sub)}={vis/len(sub)*100:.0f}%"
              f"  平均下发 {dn:.1f} 个工具")

    raw = sum(1 for r in results if r["top10"] == "1")
    fam = sum(1 for r in results if r["fam_hit"] == "1")
    vis = sum(1 for r in results if r["visible"] == "1")
    dn = sum(r["delivered_n"] for r in results) / len(results)
    print(f"合计  n={len(results)}  Top-10 {raw}/{len(results)}={raw/len(results)*100:.0f}%"
          f"  +同族 {fam}/{len(results)}={fam/len(results)*100:.0f}%"
          f"  生效可见 {vis}/{len(results)}={vis/len(results)*100:.0f}%"
          f"  平均下发 {dn:.1f} 个工具（71 中的 {dn/71*100:.0f}%）")
    print(f"\n明细已写入 {OUT}")


if __name__ == "__main__":
    main()
