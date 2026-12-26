"""想发抖音的"先说、等他点头、照原样发"台账。

    想发 = 先告诉他我怎么了、我想发什么；他说同意之后，发出去的那条
    必须是刚说的那条，不许临场另起炉灶。

窗台睡着的人"，他回"发吧"，她下一句完全可以发"食堂新出的糖醋里脊"，
而且账面上看不出任何异常。这个文件就是补上那个缺口：

- `note_from_line`：她任何一条说出口的话里带"想发/想拍……抖音"，
    就把这句原文存下来当"待批念头"；
- `save_idea`：主动行为 douyin_idea 生成了念头，直接入库；
    要发的内容跟它不搭，就不发，先把差异说出来；
- 真发出去了（`_mark_published`）才清账，中途失败不清，可以重试。
"""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path
from typing import Any, Dict, Iterable

MAX_AGE_H = 24.0
# 同一条念头在 10 分钟内重复写只留一条（她常连着说两句，别互相覆盖）
DEDUP_S = 600.0
# 相似度阈值：低于这个就当"讲的是另一件事"。中文短句按字符二元组算，
# 0.10 放过换说法、换句序，只拦真的换了题
MIN_OVERLAP = 0.10

# "想发"的判定：必须同时出现平台词和意图词，避免把"抖音上刷到"当成想发
_PLATFORM = re.compile(r"抖音|douyin", re.I)
_WANT = re.compile(r"想发|想拍|想录|想剪|想做成|要发|发条|发一条|发个")
# 系统标记：她这轮选择不开口，不算念头
_SENTINEL = re.compile(r"\[\[\s*SILENT\s*\]\]|SILENT", re.I)
# 算相似度只留汉字和字母数字：标点、空白、表情都不参与，省得被一个逗号带偏
_NOISE = re.compile(r"[^\u4e00-\u9fff0-9a-zA-Z]+")


def _data_root() -> Path:
    """插件数据根目录。跑在 AstrBot 里就用框架给的；单测/命令行跑就退回仓库。

    退回这一层是必须的：`tests/` 里用 runpy 直接加载本模块，那时没有 astrbot
    的初始化，硬导入会让整条测试挂掉。

"""
    try:
        from astrbot.core.utils.astrbot_path import get_astrbot_plugin_data_path
        return Path(get_astrbot_plugin_data_path())
    except Exception:  # noqa: BLE001 - 单测/离线场景
        env = os.environ.get("SHIHAI_PLUGIN_DATA")
        if env:
            return Path(env)
        # <repo>/src/plugins/<plugin>/modules/douyin_idea.py → <repo>/data/plugin_data
        return Path(__file__).resolve().parents[4] / "data" / "plugin_data"


def _path() -> Path:
    base = _data_root() / "shihai"
    base.mkdir(parents=True, exist_ok=True)
    return base / "douyin_idea_pending.json"


def _norm(text: str) -> str:
    return _NOISE.sub("", str(text or "")).lower()


def _bigrams(text: str) -> set:
    body = _norm(text)
    if len(body) < 2:
        return {body} if body else set()
    return {body[i:i + 2] for i in range(len(body) - 1)}


def overlap(a: str, b: str) -> float:
    """两段话的字符二元组 Jaccard。0 是完全不搭，1 是一模一样。
"""
    ga, gb = _bigrams(a), _bigrams(b)
    if not ga or not gb:
        return 0.0
    return len(ga & gb) / max(1, len(ga | gb))


def best_overlap(idea_text: str, candidates: Iterable[str]) -> float:
    """念头跟这次要发的一堆字段（caption/title/lead/draw_prompt）里最像的那个。
"""
    return max([overlap(idea_text, c) for c in candidates if str(c or "").strip()] or [0.0])


def is_idea_line(text: str) -> bool:
    """这句是不是"我想发条抖音"的那种话。
"""
    body = str(text or "").strip()
    if not body or len(body) > 400 or _SENTINEL.search(body):
        return False
    return bool(_PLATFORM.search(body) and _WANT.search(body))


def save_idea(text: str, source: str = "") -> bool:
    """把她说出口的念头存成待批。重复/空/静默都不写，返回是否真写了。
"""
    body = str(text or "").strip()
    if not body or _SENTINEL.search(body):
        return False
    # 来自抖音行为本身的那条不必再要求句子里出现"抖音"（它本来就是抖音念头）；
    # 聊天里抓的那条必须平台词 + 意图词都有，否则"抖音上刷到一个"也会被当成想发。
    if source not in ("proactive", "douyin_idea") and not is_idea_line(body):
        return False
    p = _path()
    now = time.time()
    try:
        old = json.loads(p.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 - 文件没有/坏了都当没有
        old = {}
    if (str(old.get("text") or "").strip() == body
            and now - float(old.get("ts") or 0) < DEDUP_S):
        return False
    try:
        p.write_text(json.dumps({"ts": now, "text": body, "source": source},
                                ensure_ascii=False, indent=2), encoding="utf-8")
        return True
    except Exception:  # noqa: BLE001 - 记账失败不能拦发布
        return False


def load_idea(max_age_h: float = MAX_AGE_H) -> Dict[str, Any]:
    """取还没过期的待批念头；没有就返回空 dict。
"""
    try:
        data = json.loads(_path().read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}
    text = str(data.get("text") or "").strip()
    ts = float(data.get("ts") or 0)
    if not text or not ts:
        return {}
    if max_age_h and time.time() - ts > max_age_h * 3600:
        return {}
    return {"ts": ts, "text": text, "source": str(data.get("source") or "")}


def clear_idea() -> None:
    """发出去了（或她自己放弃）就把账清了。
"""
    try:
        _path().unlink(missing_ok=True)
    except Exception:  # noqa: BLE001
        pass


def note_from_line(text: str, source: str = "chat") -> bool:
    """她刚说出口的一句话里如果带"想发抖音"，存成待批念头。
"""
    return save_idea(text, source=source)


def idea_block(max_age_h: float = MAX_AGE_H) -> str:
    """塞进 system 的一句提醒：手上还有一条没发的念头，他说发就发这条。
"""
    idea = load_idea(max_age_h)
    if not idea:
        return ""
    return ("\n【还没发的抖音念头】你前面跟鑫鑫说的是：「"
            + idea["text"]
            + "」——他要是说可以发/发吧，就发这一条：caption 照它写"
              "（第一句落在那个画面上），别换成别的题目。")


def drift_message(idea_text: str) -> str:
    """这次要发的内容跟待批念头不搭时的回话。
"""
    head = idea_text if len(idea_text) <= 80 else idea_text[:78] + "…"
    return ("先等一下：你刚才跟鑫鑫说的是「" + head + "」，这次要发的却是另一件事。"
            "要发就按刚才那条写（caption 第一句落在那个画面上）；"
            "真改了主意，先跟他说一句新的那条是什么，再说发。")
