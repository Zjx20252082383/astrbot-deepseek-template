# -*- coding: utf-8 -*-
"""P1 验收第二条：用真实语料量一遍新解析器的**诊断用**指标。

注意：这里的"覆盖率"= 能不能出绝对时间，是**诊断**指标，不是验收指标。
它会骗人（`刚刚…明天9:00-11:30` 出的是合法绝对时间，只是指向错的那天）。
验收口径是人工标注集 `tests/data/temporal_gold.json`（窗数量召回 + 端点准确率），
见 `tests/test_gold_temporal.py`。

只读，不改任何库。跑法：
    python tools/coverage_temporal.py
    python tools/coverage_temporal.py --json out.json
"""
from __future__ import annotations

import argparse
import json
import pathlib
import re
import sys
from collections import Counter

ROOT = pathlib.Path(__file__).resolve().parents[2]
PLUG = ROOT / "data" / "plugins" / "astrbot_plugin_shihai_behavior"
sys.path.insert(0, str(PLUG))

from temporal.resolver import CST, resolve  # noqa: E402
from datetime import datetime  # noqa: E402

SNAP = ROOT / "data" / "plugin_data" / "astrbot_plugin_qq_toolbox" / "memory_v2" / "event_snapshot.json"

REL_WORDS = ("今天", "明天", "后天", "昨天", "前天", "今晚", "明晚", "昨晚",
             "这周", "本周", "下周", "上周", "周一", "周二", "周三", "周四",
             "周五", "周六", "周日", "星期", "礼拜", "待会", "回头", "晚点")
# 只有时间词、没有日期的句子不算"有相对时间"
RX_ANY_TIME = re.compile(
    r"(\d{1,2}\s*[:：]\s*\d{2})|(\d{1,2}\s*点)|(月\s*\d{1,2})|(20\d{2}-\d{1,2}-\d{1,2})"
    r"|(今天|明天|后天|昨天|前天|今晚|明晚|昨晚|周[一二三四五六日天]|星期|礼拜)")


def anchor_of(rec) -> float:
    ts = rec.get("ts") or 0
    if not ts:
        return datetime.now(CST).timestamp()
    return float(ts)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", default="")
    args = ap.parse_args()

    recs = json.loads(SNAP.read_text(encoding="utf-8"))
    total = len(recs)
    has_time_word = [r for r in recs if RX_ANY_TIME.search(str(r.get("content", "")))]
    resolvable, by_precision, samples, misses = [], Counter(), [], []

    for r in has_time_word:
        txt = str(r.get("content", ""))
        res = resolve(txt, anchor=anchor_of(r))
        if res.ok:
            resolvable.append(r)
            by_precision[res.first.precision] += 1
            if len(samples) < 8:
                samples.append({"text": txt, "reason": res.reason,
                                "start": res.first.render_human() if hasattr(res.first, "render_human") else ""})
        else:
            misses.append({"text": txt, "why": res.reason or "未识别"})

    rel_only = [r for r in has_time_word
                if any(w in str(r.get("content", "")) for w in REL_WORDS)]
    rel_ok = [r for r in rel_only
              if resolve(str(r.get("content", "")), anchor=anchor_of(r)).ok]

    out = {
        "events_total": total,
        "events_with_time_word": len(has_time_word),
        "events_with_relative_word": len(rel_only),
        "resolved": len(resolvable),
        "resolved_relative": len(rel_ok),
        "coverage_of_time_word": round(len(resolvable) / max(1, len(has_time_word)), 4),
        "coverage_of_relative_word": round(len(rel_ok) / max(1, len(rel_only)), 4),
        "by_precision": dict(by_precision),
        "sample_hits": samples,
        "misses": misses[:20],
    }
    print(json.dumps(out, ensure_ascii=False, indent=2))
    if args.json:
        pathlib.Path(args.json).write_text(
            json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
