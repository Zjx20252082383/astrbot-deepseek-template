# -*- coding: utf-8 -*-
"""她说「画好了」的时候，得真有一张图。

凭据只有两处：画图插件 outputs 目录里每张图的落盘时间，
以及 recent_artifacts.json 里 draw 的记录。两处都翻不到新图，
就说明这张画不存在——不管她描述得多真。

这里只做判断和改写，不替她画：要不要真画由调用方决定。
"""

from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any, List, Tuple

DRAW_PLUGIN = "astrbot_plugin_dafeiyu_draw"

# 完成体：说了就等于宣布「这张已经出来了」
_DONE_RE = re.compile(
    r"(画|涂|描)(好|完|成|出来|上了)了"
    r"|(画|涂)了[一两这那]?[张幅]"
    r"|画到一半|画了一半|画了几笔|笔还抖")

# 未来体：嘴上说要画，手里还没动
_FUTURE_RE = re.compile(
    r"(现在|这就|马上|立刻|待会儿?|等会儿?|回头)[，,]?\s*画"
    r"|我给你画|我画一张|我画个|我画幅|我起个稿")

# 问句不算宣告：句末带「吗/么」或问号，都是在问，不是在宣布画完了
_ASK_TAIL = ("吗", "么")
# 否认/否定：这些说法一出现，就是"没画"的意思，不能当成宣告
_DENY = ("没画", "还没", "画不成", "画不了", "不画", "不是我画的", "不是我画",
         "没在画", "没动笔")

_SENT_SPLIT = re.compile(r"(?<=[。！？!?；;\n])")

# 被删掉的那句的补充说明：开头是这些词，说明它只是前一句的尾巴
_TAIL_WORDS = ("没擦", "没有擦", "留着", "那笔", "笔还", "那一笔", "还没改",
               "没改", "就那样", "没舍得")


# ---------------------------------------------------------------- 凭据

def _data_root() -> Path:
    try:
        from astrbot.core.utils.astrbot_path import get_astrbot_plugin_data_path

        return Path(get_astrbot_plugin_data_path())
    except Exception:  # noqa: BLE001 - 取不到就退到仓库内相对路径
        return Path("data/plugin_data")


def outputs_dir() -> Path:
    return _data_root() / DRAW_PLUGIN / "outputs"


def usage_file() -> Path:
    return outputs_dir().parent / "draw_usage.json"


def _artifacts_path(shihai_dir: Any = None) -> Path:
    base = Path(shihai_dir) if shihai_dir else (_data_root() / "shihai")
    return base / "recent_artifacts.json"


def last_draw_ts(shihai_dir: Any = None) -> float:
    """最近一张真图的时间：文件落盘时间与画图记录取大者。"""
    ts = 0.0
    try:
        for p in outputs_dir().glob("*.png"):
            ts = max(ts, p.stat().st_mtime)
    except OSError:
        pass
    try:
        raw = json.loads(_artifacts_path(shihai_dir).read_text(encoding="utf-8"))
        rows = (raw.get("items") or {}).get("draw") or []
        for row in rows:
            ts = max(ts, float(row.get("t") or 0))
    except Exception:  # noqa: BLE001 - 账本坏了就当没有
        pass
    return ts


def drawn_today() -> int:
    """今天新画了几张（按画图的用量账，读不到就按文件日期数）。"""
    try:
        d = json.loads(usage_file().read_text(encoding="utf-8") or "{}")
        if str(d.get("date")) == time.strftime("%Y-%m-%d"):
            return int(d.get("count") or 0)
    except Exception:  # noqa: BLE001
        pass
    today = time.strftime("%Y-%m-%d")
    n = 0
    try:
        for p in outputs_dir().glob("*.png"):
            if time.strftime("%Y-%m-%d", time.localtime(p.stat().st_mtime)) == today:
                n += 1
    except OSError:
        pass
    return n


def recent_draws(shihai_dir: Any = None, n: int = 3) -> List[Tuple[float, str]]:
    """最近几张画：(时间戳, 画面描述)。"""
    try:
        raw = json.loads(_artifacts_path(shihai_dir).read_text(encoding="utf-8"))
        rows = (raw.get("items") or {}).get("draw") or []
    except Exception:  # noqa: BLE001
        return []
    out: List[Tuple[float, str]] = []
    for row in rows[-max(1, int(n)):]:
        out.append((float(row.get("t") or 0), str(row.get("k") or "")[:40]))
    return out


def _hm(ts: float) -> str:
    if ts <= 0:
        return ""
    return time.strftime("%m-%d %H:%M", time.localtime(ts))


def fact_block(shihai_dir: Any = None) -> str:
    """她能引用的画图事实。清单外的画，一律不存在。"""
    today = drawn_today()
    rows = recent_draws(shihai_dir, 3)
    if not rows and today == 0:
        return ("\n【你画过什么】今天一张也没画过，之前也没有留下画。"
                "被问到最近的画，就照实说没有，别描述一幅不存在的画。\n")
    lines = [f"- {_hm(ts)}　{k}" for ts, k in rows if k]
    head = f"\n【你画过什么】今天新画了 {today} 张。"
    if lines:
        head += "最近这几张是你真画出来的：\n" + "\n".join(lines)
    head += ("\n（只以这份清单为准：清单里没有的画面，你没有画过，不许描写它的细节；"
             "被问到就说没有。）\n")
    return head


# ---------------------------------------------------------------- 说法

def _sentences(text: str) -> List[str]:
    return [s for s in _SENT_SPLIT.split(str(text or "")) if s]


def _is_claim(sentence: str) -> bool:
    s = str(sentence or "").strip()
    if "画" not in s and "涂" not in s:
        return False
    if "？" in s or "?" in s:
        return False
    if s.endswith(_ASK_TAIL):
        return False
    if any(w in s for w in _DENY):
        return False
    return bool(_DONE_RE.search(s))


def claims_done(text: str) -> List[str]:
    """宣告「已经画完/画过」的句子。"""
    return [s for s in _sentences(text) if _is_claim(s)]


def claims_future(text: str) -> str:
    """宣告「现在就画」的原话（要拿去真的画）。没有就返回空串。"""
    for s in _sentences(text):
        if "画" not in s:
            continue
        if "？" in s or "?" in s:
            continue
        if _FUTURE_RE.search(s):
            return s.strip()
    return ""


def strip_done(text: str) -> Tuple[str, int]:
    """把宣告画完的句子整句删掉，返回 (剩下的文本, 删了几处)。

    紧跟在后面的补充句（「没擦，留着倒像…」这种）也一起删：前一句没了，
    它就成了没有主语的半截话，读起来比不说更怪。
    """
    kept: List[str] = []
    removed = 0
    prev_removed = False
    for s in _sentences(text):
        body = s.strip()
        if _is_claim(s):
            removed += 1
            prev_removed = True
            continue
        if prev_removed and body.startswith(_TAIL_WORDS):
            removed += 1
            continue
        prev_removed = False
        kept.append(s)
    out = "".join(kept).strip()
    out = re.sub(r"\n{3,}", "\n\n", out)
    return out, removed


def done_within(text: str, within: float = 6 * 3600.0,
                shihai_dir: Any = None) -> bool:
    """她这一句说的「画完了」有没有对应的真图。"""
    if not claims_done(text):
        return True
    ts = last_draw_ts(shihai_dir)
    return bool(ts) and (time.time() - ts) <= within
