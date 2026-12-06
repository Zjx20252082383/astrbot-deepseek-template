# -*- coding: utf-8 -*-
"""离线预演：下架 TOOL_DENY 后，每轮携带 schema 字符与调用侧 token 的变化。

数据源：runtime_tools.json（每工具 schema 字符）+ astrbot.log 里 486 条
「[toolrag] 动态裁剪 … 保留=…」的真实保留列表。只读，不改任何运行态。
"""
import json
import re
from pathlib import Path

ROOT = Path(r"E:\Users\zjx\Desktop\deepseek接QQ小号")
LOG = ROOT / "data" / "logs" / "astrbot.log"
RUNTIME = ROOT / "data" / "plugin_data" / "astrbot_plugin_qq_toolbox" / "runtime_tools.json"

DENY = {"uapi_misc_weather", "uapi_misc_hotboard", "uapi_misc_holiday-calendar",
        "web_search_tavily", "tavily_extract_web_page"}
# 已在源码里压缩、但运行清单还是旧值：用离线重算值覆盖（tools/_schema_probe.py 输出）
OVERRIDE = {"post_douyin": 1067}
KEEP_RE = re.compile(r"保留=([^\s]+)")

# 单价（元/百万 token），与 analyze_token_usage.py 一致
P_MISS, P_HIT = 2.0, 0.04


def schema_chars(t):
    return len(json.dumps(
        {"name": t["name"], "description": t.get("description", "") or "",
         "parameters": t.get("parameters") or {}},
        ensure_ascii=False, default=str))


def main():
    rows = json.load(open(RUNTIME, encoding="utf-8"))
    smap = {t["name"]: schema_chars(t) for t in rows}
    smap.update(OVERRIDE)

    keeps = []
    with open(LOG, encoding="utf-8", errors="ignore") as f:
        for line in f:
            if "动态裁剪" not in line:
                continue
            m = KEEP_RE.search(line)
            if m:
                keeps.append([x.strip() for x in m.group(1).split(",") if x.strip()])
    if not keeps:
        print("没有可用保留列表")
        return

    before = [sum(smap.get(k, 0) for k in ks) for ks in keeps]
    after = [sum(smap.get(k, 0) for k in ks if k not in DENY) for ks in keeps]
    n = len(keeps)
    avg_b, avg_a = sum(before) / n, sum(after) / n
    print("样本轮数: %d" % n)
    print("每轮携带 schema 字符：%.0f → %.0f（省 %.0f，%.1f%%）"
          % (avg_b, avg_a, avg_b - avg_a, 100.0 * (avg_b - avg_a) / avg_b))

    # 按中文≈1 token/字、英文/符号≈0.3 token/字符粗估（与 diag 的 ctx_cn 同口径近似）
    ratio = 0.55  # 实测 8,602 字符 ≈ 4.7k token 的比例回代
    tok_b, tok_a = avg_b * ratio, avg_a * ratio
    print("折 token：约 %.0f → %.0f（每轮省 %.0f token）" % (tok_b, tok_a, tok_b - tok_a))

    # 全部算在未命中（最保守：工具块跟随 system 只在首轮可缓存）
    saved_yuan = (tok_b - tok_a) / 1e6 * (P_MISS - P_HIT)
    print("每轮省钱（按未命中计）：%.4f 元" % saved_yuan)
    for rpd in (100, 233):
        print("  %d 轮/天 → %.2f 元/天，月化 %.0f 元" % (rpd, saved_yuan * rpd, saved_yuan * rpd * 30))

    hit = {k: sum(1 for ks in keeps if k in ks) for k in DENY}
    print("\n下架清单实际出现率：")
    for k, c in sorted(hit.items(), key=lambda kv: -kv[1]):
        print("  %-30s %4d 轮 (%5.1f%%)  字符 %5d" % (k, c, 100.0 * c / n, smap.get(k, 0)))


if __name__ == "__main__":
    main()
