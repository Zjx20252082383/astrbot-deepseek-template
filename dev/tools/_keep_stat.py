# -*- coding: utf-8 -*-
"""统计 [toolrag] 裁剪后保留列表的工具出现频率，并按 schema 字符算每轮携带成本。"""
import json
import re
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(r"E:\Users\zjx\Desktop\deepseek接QQ小号")
LOG = ROOT / "data" / "logs" / "astrbot.log"
RUNTIME = ROOT / "data" / "plugin_data" / "astrbot_plugin_qq_toolbox" / "runtime_tools.json"

KEEP_RE = re.compile(r"保留=([^\s]+)")
CUT_RE = re.compile(r"动态裁剪\s*(\d+)\s*->\s*(\d+)[，,]\s*schema\s*(\d+)\s*->\s*([\d~]+)")


def schema_chars(tool):
    return len(json.dumps(
        {"name": tool["name"], "description": tool.get("description", "") or "",
         "parameters": tool.get("parameters") or {}},
        ensure_ascii=False, default=str))


def main():
    rows = json.load(open(RUNTIME, encoding="utf-8"))
    smap = {t["name"]: schema_chars(t) for t in rows}

    cnt = Counter()
    round_chars = []
    rounds = 0
    samples = []
    with open(LOG, encoding="utf-8", errors="ignore") as f:
        for line in f:
            if "动态裁剪" not in line:
                continue
            m = KEEP_RE.search(line)
            if not m:
                continue
            keep = [x.strip().strip("'\"") for x in m.group(1).split(",") if x.strip()]
            rounds += 1
            cnt.update(keep)
            round_chars.append(sum(smap.get(k, 0) for k in keep))
            if len(samples) < 2:
                samples.append(line.strip()[-260:])
            if CUT_RE.search(line) and len(samples) < 3:
                pass

    print("裁剪轮数:", rounds)
    for s in samples:
        print("样例:", s)
    if not rounds:
        return
    avg = sum(round_chars) / rounds
    print("每轮携带 schema 字符均值: %.0f" % avg)
    print("每轮若含抖音5工具: n/a")

    print("\n%-32s %6s %8s %10s %s" % ("工具", "出现", "占比", "字符", "每轮均摊字符"))
    items = sorted(cnt.items(), key=lambda kv: -kv[1] * smap.get(kv[0], 0))
    for name, c in items[:25]:
        ch = smap.get(name, 0)
        print("%-32s %6d %7.1f%% %10d %10.1f" % (name, c, 100.0 * c / rounds, ch, ch * c / rounds))

    watch = ["web_search_bocha", "web_search_tavily", "uapi_misc_hotboard",
             "uapi_misc_holiday-calendar", "uapi_misc_weather", "post_douyin",
             "douyin_search", "douyin_feed", "check_likes", "submit_douyin_code",
             "reply_douyin_comment", "read_douyin_comments"]
    print("\n--- 关注项 ---")
    tot_w = 0.0
    for name in watch:
        c = cnt.get(name, 0)
        ch = smap.get(name, 0)
        per = ch * c / rounds
        tot_w += per
        print("%-32s 出现 %4d (%5.1f%%)  字符 %5d  每轮均摊 %6.1f" % (name, c, 100.0 * c / rounds, ch, per))
    print("上述 12 项每轮均摊合计: %.0f 字符" % tot_w)


if __name__ == "__main__":
    main()
