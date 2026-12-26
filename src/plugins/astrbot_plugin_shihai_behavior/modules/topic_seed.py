# -*- coding: utf-8 -*-
"""自己起话头的素材层：让她开口时手里有真东西，而不是空泛的想念。

要治的问题是「空」：`_generate` 的 chat 分支只给了时钟、人格、意图包
（记忆条目 + 情绪）、最近对话、三句语录。没人说话时，她手里一条具体的
事情都没有，只能吐「有点想跟你说说话」这种正确的废话；或者顺手续编一个
没发生过的细节。

所以这里不生成任何文字，只做一件事：把**她手上真的有几件事**摊开，标清来源，
让她只能从里面挑一条当话头，并在生成后核对这句话是不是真的落到了其中一条上。
落不住的，按空话拦掉（她自己选沉默，不重试、不烧第二次调用）。

素材四类，全部是盘上已有的真实记录，不新建账本：
    · 刷到的抖音 data/plugin_data/shihai/douyin_watch.json 的 items[].briefs
    · 她自己一个人时写的 self_ledger.jsonl（自主动手留下的那几句）
    · 本子上写着想做的 book.jsonl（self_book.open_rows）
    · 今天真发生过的事 由 main 注入（记忆层时间线，取不到就不给）

纪律：任何解析失败一律返回"没有"，绝不抛异常挡住开口链路。
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

DOUYIN_FILE = "douyin_watch.json"
LEDGER_FILE = "self_ledger.jsonl"
DOUYIN_DAYS = 10          # 十天前的视频别再当"我刷到"
LEDGER_DAYS = 5           # 五天前自己写的话还热乎
MAX_ITEMS = 5             # 一次最多摆五条：再多她就只会一条条报菜名
MIN_RUN = 4               # 判定"真落到这条素材上"的最短公共子串长度

# 刷视频抓回来的原始文本里混着这些，标题里出现就不是标题
_UI_NOISE = ("用户", "综合", "视频", "筛选", "图片", "搜索", "推荐", "关注", "点赞",
             "评论", "分享", "收藏", "直播", "广告", "展开", "更多", "登录")


def _hhmm_ts(ts: float) -> str:
    return time.strftime("%m-%d %H:%M", time.localtime(ts))


def _today_cut(ts: float, days: int) -> float:
    return float(ts) - days * 86400.0


def _clean_brief(text: Any) -> str:
    """把一条视频 brief 洗成能当话头说的一句话。
"""
    t = str(text or "").replace("\r", " ").replace("\n", " ")
    t = re.sub(r"@\S+", " ", t)          # @作者
    t = t.replace("#", " ")              # #话题（直接删会把整句吃掉，换成空格）
    t = t.replace("…", " ").replace("·", " ")
    t = re.sub(r"\s+", " ", t).strip(" ，。、：:;；-|")
    if not (8 <= len(t) <= 46):
        return ""
    if any(w in t for w in _UI_NOISE):
        return ""
    # 纯数字/时长/点赞量：英文字母和数字占比太高就不是一句话
    cn = len(re.findall(r"[\u4e00-\u9fff]", t))
    if cn < 5:
        return ""
    return t


def _cut_sentence(text: Any, limit: int = 62) -> str:
    """取一句话当素材：超长就在最近的句读处断，不留半截逗号。
"""
    t = re.sub(r"\s+", " ", str(text or "")).strip()
    if len(t) <= limit:
        return t
    seg = t[:limit]
    for ch in ("。", "；", "！", "？", "，", "、"):
        k = seg.rfind(ch)
        if k >= 20:
            return seg[:k + 1]
    return seg


def _lcs_run(a: str, b: str) -> int:
    """最长公共子串长度（只有中文和数字参与，标点不算）。
"""
    na = re.sub(r"[^\w\u4e00-\u9fff]+", "", str(a or ""))
    nb = re.sub(r"[^\w\u4e00-\u9fff]+", "", str(b or ""))
    if not na or not nb:
        return 0
    best = 0
    prev = [0] * (len(nb) + 1)
    for i in range(1, len(na) + 1):
        cur = [0] * (len(nb) + 1)
        ca = na[i - 1]
        for j in range(1, len(nb) + 1):
            if ca == nb[j - 1]:
                cur[j] = prev[j - 1] + 1
                if cur[j] > best:
                    best = cur[j]
        prev = cur
    return best


class TopicSeed:
    """素材清单：给提示词一块料，并回答"这句话落到哪一条上了"。
"""

    def __init__(self, data_dir: Any,
                 book_fn: Optional[Callable[[], List[Dict[str, Any]]]] = None) -> None:
        self.data_dir = Path(data_dir)
        # 本子读法由 main 注入（self_book 自己知道路径与状态），这里不重复实现
        self.book_fn = book_fn

    # ---------------- 四类素材 ----------------
    def _douyin(self, now: float) -> List[Dict[str, str]]:
        try:
            raw = json.loads((self.data_dir / DOUYIN_FILE).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        items = raw.get("items") or []
        cut = _today_cut(now, DOUYIN_DAYS)
        out: List[Dict[str, str]] = []
        seen: set = set()
        for it in reversed(items[-24:]):
            try:
                at = float(it.get("at") or 0)
            except (TypeError, ValueError):
                continue
            if at < cut or it.get("off_target"):
                continue
            pick = ""
            for b in (it.get("briefs") or []):
                cand = _clean_brief(b)
                if cand and cand not in seen:
                    pick = cand
                    break
            if not pick:
                continue
            seen.add(pick)
            out.append({"src": "douyin", "key": pick[:24],
                        "when": _hhmm_ts(at), "text": pick})
            if len(out) >= 3:
                break
        return out

    def _ledger(self, now: float) -> List[Dict[str, str]]:
        try:
            lines = (self.data_dir / LEDGER_FILE).read_text(encoding="utf-8").splitlines()
        except OSError:
            return []
        cut = _today_cut(now, LEDGER_DAYS)
        out: List[Dict[str, str]] = []
        for ln in reversed(lines[-40:]):
            try:
                row = json.loads(ln)
            except ValueError:
                continue
            text = _cut_sentence(row.get("text"))
            if len(text) < 12:
                continue
            when = str(row.get("when") or "")

            try:
                ts = time.mktime(time.strptime(when[:16], "%Y-%m-%d %H:%M"))
            except (ValueError, TypeError):
                continue
            if ts < cut:
                continue
            out.append({"src": "ledger", "key": text[:24],
                        "when": when[5:16], "text": text})
            if len(out) >= 2:
                break
        return out

    def _book(self) -> List[Dict[str, str]]:
        fn = self.book_fn
        if not callable(fn):
            return []
        try:
            rows = fn() or []
        except Exception:  # noqa: BLE001 - 本子坏了就当没有
            return []
        out: List[Dict[str, str]] = []
        for r in rows:
            want = _cut_sentence(r.get("want"), 46)
            if len(want) < 4:
                continue
            out.append({"src": "book", "key": want[:24], "when": "", "text": want})
            if len(out) >= 2:
                break
        return out

    def _events(self) -> List[Dict[str, str]]:
        fn = getattr(self, "events_fn", None)
        if not callable(fn):
            return []
        try:
            rows = fn() or []
        except Exception:  # noqa: BLE001 - 记忆层读不到就当没有
            return []
        out: List[Dict[str, str]] = []
        for row in rows:
            text = _cut_sentence(row, 52)
            if len(text) < 8:
                continue
            out.append({"src": "today", "key": text[:24], "when": "", "text": text})
            if len(out) >= 2:
                break
        return out

    def candidates(self, now: Optional[float] = None,
                   skip: Optional[set] = None) -> List[Dict[str, str]]:
        """按来源轮流取，避免五条全是抖音；最近说过的那条不再上桌。
"""
        now = float(now or time.time())
        skip = skip or set()
        pools = [self._douyin(now), self._book(), self._ledger(now), self._events()]
        out: List[Dict[str, str]] = []
        taken: set = set()
        for i in range(3):
            for pool in pools:
                if i >= len(pool):
                    continue
                row = pool[i]
                if row["key"] in skip or row["key"] in taken:
                    continue
                taken.add(row["key"])
                out.append(row)
                if len(out) >= MAX_ITEMS:
                    return out
        return out

    # ---------------- 提示块 ----------------
    @staticmethod
    def _line(row: Dict[str, str]) -> str:
        if row["src"] == "douyin":
            return f"- [{row['when']} 刷到的] {row['text']}"
        if row["src"] == "ledger":
            return f"- [{row['when']} 你自己一个人待着时写的] {row['text']}"
        if row["src"] == "book":
            return f"- [本子上你写着想做的] {row['text']}"
        return f"- [今天真发生过的] {row['text']}"

    def block(self, now: Optional[float] = None,
              skip: Optional[set] = None,
              ongoing: bool = False) -> Tuple[str, List[Dict[str, str]]]:
        """返回 (提示块, 本次摆出来的素材)。没料就返回 ("", [])，不硬编。
"""
        rows = self.candidates(now=now, skip=skip)
        if not rows:
            return "", []
        head = ("\n【你手上真有几件事】（都是真发生过的，方括号里是来源；"
                "说的时候照实交代来源，别换一种说法）\n"
                + "\n".join(self._line(r) for r in rows) + "\n")
        if ongoing:
            # 刚聊过：素材只能当「顺口想起来」的一件，不许硬拐话题
            tail = ("\n（刚才你们还在说话。这些素材当「顺口想起来」用：能自然接到"
                    "刚说的那件事上就提一句，接不上就接着刚才的说，别硬转话题。）\n")
            return head + tail, rows
        tail = (
            "\n【这回轮到你起个话头】从上面挑一条，只挑一条，别一条条报菜名。\n"
            "- 刷到的就用「刷到」说（「我刷到一个…」），不许写成你亲眼看见、亲身在场；\n"
            "  自己写的、本子上的也照实说来源（「我自己记过一句」「我本子上写着想…」）。\n"
            "- 必须落到那条里的具体一点：哪个画面、哪句话、哪一处，再带你自己的看法或"
            "感受。只有感受、没有具体东西，就是空话，别说。\n"
            "- 不借机催他做事，不要出现「你该」「记得」，也别问他「要不要我…」。\n"
            "- 一句话，20~70 字。一条都提不起兴致，就只输出 "
            "[[SILENT]]，不用硬找话题。\n")
        return head + tail, rows

    # ---------------- 生成后核对 ----------------
    @staticmethod
    def matched(rows: List[Dict[str, str]], text: str,
                min_run: int = MIN_RUN) -> List[Dict[str, str]]:
        """这句话落到了哪几条素材上（空 = 一条都没落到，按空话处理）。
"""
        out: List[Dict[str, str]] = []
        for row in rows or []:
            if _lcs_run(text, row.get("text")) >= min_run:
                out.append(row)
        return out
