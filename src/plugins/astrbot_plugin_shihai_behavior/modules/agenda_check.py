# -*- coding: utf-8 -*-
"""晨报只认 commitments 里的「open」，可 open 不等于「还没发生」。那本账
    只在三种情况下才关：到点提醒过、他自己说不用了、或者被人手动删掉。
    早报照样把它念一遍——这就是「她记岔了」的真实来源。

    核验不做推断、不做时间算术，只查三件能被机器判定的事：
    1) 状态是不是还 open（别把已关掉的账又念一次）；
    2) 到期时间是不是已经过去（过去的不该出现在「今天要做」里）；
    3) 他本人有没有在逐字库里说过「考完了 / 取消了 / 不用了」这类
    完成信号，且那句话里提到了这条账的关键词。

    剔掉不等于改账：核验只负责「今天不念它」+ 记一行审计，账本状态还是
    由 commitments 自己管——两处都改会让状态互相打架。

设计约束：
    - 纯函数，不依赖 astrbot，可以命令行直接跑测试；
    - transcript 走传入的 store（有 get_range 就行），没有就跳过第 3 条；
    - 判不出来的一律放行（宁可念一条旧账，也不能把真事吞掉）。
"""
from __future__ import annotations

import json
import os
import re
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple

# 「这件事已经过去了」的表达。只收明确的完成/取消，不收「快考完了」这类
# 进行中的说法——后者出现在提醒前，账还得继续留。
_DONE_WORDS = (
    "考完了", "考过了", "已经考", "早就考", "考掉了", "上完了", "上过了",
    "做完了", "写完了", "交了", "交掉了", "办完了", "办过了", "搞定了",
    "结束了", "过去了", "去过了", "完成了", "通过了",
    # 口语里更常见的裸说法：「考完就过了」「体测做完了」。这一组只在关键词
    # 同时命中时才生效，不会单独判（见 _completion_evidence 的双条件）。
    "考完", "上完", "做完", "写够", "交完", "办完", "弄完", "练完",
)
_CANCEL_WORDS = (
    "取消了", "不用了", "不用提醒", "不去了", "不参加", "别提醒", "撤了",
    "改期了", "推迟了",
)
_SIGNAL_WORDS = _DONE_WORDS + _CANCEL_WORDS

# 从账本那句话里剥掉的祈使外壳，剩下的才是这件事本身的关键词。
_SHELL = (
    "提醒我", "提醒你", "提醒", "喊我", "喊你", "叫我", "叫你", "帮我记着",
    "帮我记", "记着", "记得", "别忘了", "别忘记", "到时候", "到点", "提前",
    "跟我说一声", "跟我说", "说一声", "提他一句", "提一句", "提我一句",
    "一下", "一声",
)
_STOP_CHARS = set("的了是在和与就都也还很太把被给对从向着这那有没不要会能可以")

# 时间前缀：切出来的段常常是「明天上午」「后天下午」这种，剥掉再判。
_TIME_LEAD = ("今天", "明天", "后天", "大后天", "上午", "下午", "中午", "晚上",
              "早上", "本周", "这周", "下周", "周末")

# 太泛的词不参与匹配：命中「今天」不代表命中这条账。
_GENERIC = {"今天", "明天", "后天", "上午", "下午", "晚上", "早上", "中午",
            "点", "分", "小时", "分钟", "时间", "事情", "这个", "那个"}


def item_keywords(text: str, max_n: int = 6) -> List[str]:
    """从一条账里取出可用于「他后来的话」的关键词。

    里的数字和符号会把词粘成「30数学竞赛」，所以数字一律当分隔符）→ 剥掉
    时间前缀 → 太长的段切 4 字滑窗。中文里一件事的名字通常就是那几个字
    （「数学竞赛」「体测」「模电期末」），不引入分词库。

"""
    body = str(text or "").strip()
    for s in _SHELL:
        body = body.replace(s, " ")
    words: List[str] = []
    for seg in re.findall(r"[\u4e00-\u9fa5]{2,}", body):
        for lead in _TIME_LEAD:
            if seg.startswith(lead):
                seg = seg[len(lead):]
                break
        if len(seg) < 2:
            continue
        if len(seg) <= 6:
            cands = [seg]
        else:
            cands = [seg[i:i + 4] for i in range(0, len(seg) - 3)]
        for c in cands:
            if len(c) < 2 or c in _GENERIC:
                continue
            if all(ch in _STOP_CHARS for ch in c):
                continue
            if c not in words:
                words.append(c)
    words.sort(key=len, reverse=True)
    return words[:max_n]


# 鑫鑫口述时会把“怎么提醒”也一起说进来。这些是给系统的操作说明，不是事项本身；
# 晨报再原样念一遍，就会像套模板。只剥明确的元话语，不做泛化改写。
_META_CLAUSE_RES = (
    re.compile(
        r"[，,；;]?\s*我不催[，,；;]?\s*(?:到点|到时)?[^。！？\n]*"
        r"(?:记着|说一声|提醒|叫你|自己)[^。！？\n]*[。！？]?"
    ),
    re.compile(
        r"[，,；;]?\s*(?:到点|到时)[^。！？\n]*"
        r"(?:我自己|不用你|记着|提醒你|叫你)[^。！？\n]*[。！？]?"
    ),
    re.compile(r"[，,；;]?\s*不用你再?(?:催|提醒|记着)[^。！？\n]*[。！？]?"),
)
_DISPLAY_SHELL_WORDS = (
    "提他一句", "提她一句", "提我一句",
    "跟我说一声", "提醒我一声", "提醒你一声",
)
_TRAILING_TIME_PAREN_RE = re.compile(
    r"\s*[（(][^（）()]{0,40}"
    r"(?:周[一二三四五六日]|\d{1,2}\s*[:：]\d{2}|\d{1,2}-\d{1,2})"
    r"[^（）()]{0,40}[）)]\s*$"
)


def display_text(text: str) -> str:
    """把承诺原文整理成晨报里能直接给人看的事项名，不改账本。"""
    original = str(text or "").strip()
    if not original:
        return ""
    body = original
    for rx in _META_CLAUSE_RES:
        body = rx.sub(" ", body)
    for word in _DISPLAY_SHELL_WORDS:
        body = body.replace(word, " ")
    body = re.sub(r"\s+", " ", body)
    body = re.sub(r"\s*([，,。；;：:])\s*", r"\1", body)
    body = re.sub(r"\s+([）)])", r"\1", body)
    body = re.sub(r"([（(])\s+", r"\1", body)
    body = re.sub(r"\s+([（(])", r"\1", body)
    body = re.sub(r"[，,；;：:]+(?=[。！？]|$)", "", body)
    body = body.strip(" ，,。；;：:")
    return body or original


def strip_trailing_time_paren(text: str) -> str:
    """外部已经算出时间标签时，去掉正文末尾重复的时间括号。"""
    return _TRAILING_TIME_PAREN_RE.sub("", str(text or "")).strip()


def _owner_rows(transcript: Any, t0: float, t1: float,
                limit: int = 0) -> List[Dict[str, Any]]:
    """取 owner 说过的话（从这笔账被记下那一刻起）。

    注意**不能只留最近 N 条**：最早的账可能隔了两周才被核验，截尾会把它
    所以默认不截；每条账按自己的 created_ts 在用时二次过滤。

"""
    if transcript is None or not hasattr(transcript, "get_range"):
        return []
    try:
        rows = transcript.get_range(float(t0), float(t1))
    except Exception:  # noqa: BLE001 - 读不到就当没有证据，不影响放行
        return []
    rows = [r for r in rows if str(r.get("role") or "") == "user"]
    return rows[-int(limit):] if limit and len(rows) > limit else rows


def _completion_evidence(text: str, keywords: Sequence[str],
                         rows: Sequence[Dict[str, Any]],
                         since: float = 0.0) -> Optional[Dict[str, Any]]:
    """在他后来的话里找「提到这件事 + 说它已经完了」的那一句。
"""
    if not rows or not keywords:
        return None
    for r in rows:
        if float(r.get("ts") or 0.0) < since:
            continue
        body = str(r.get("content") or "")
        if not body or not any(s in body for s in _SIGNAL_WORDS):
            continue
        if not any(k in body for k in keywords):
            continue
        return {"said": body[:120], "ts": float(r.get("ts") or 0.0)}
    return None


def verify_commitments(items: Sequence[Any], *, transcript: Any = None,
                       now: Optional[float] = None,
                       check_overdue: bool = True,
                       ) -> Tuple[List[Any], List[Dict[str, Any]]]:
    """逐条核验承诺账。

    check_overdue：晨报要 True（今天不该再念昨天的事）；到点提醒要 False——
    提醒的场景本来就是「due 刚到」，用过期的尺子去量会把所有该提醒的全剔掉。

    返回 (留下的, 剔掉的)。剔掉的一份是 dict：
    {"text", "reason", "detail", "due_ts", "evidence"}

"""
    now = float(now or time.time())
    kept: List[Any] = []
    dropped: List[Dict[str, Any]] = []


    t0 = now
    for x in items:
        try:
            c = float(getattr(x, "created_ts", 0) or 0)
        except (TypeError, ValueError):
            c = 0.0
        if c and c < t0:
            t0 = c
    rows = _owner_rows(transcript, t0 - 60.0, now) if transcript is not None else []

    for x in items:
        text = str(getattr(x, "text", "") or "").strip()
        status = str(getattr(x, "status", "open") or "open").strip().lower()
        try:
            due_ts = float(getattr(x, "due_ts", 0) or 0)
        except (TypeError, ValueError):
            due_ts = 0.0
        try:
            created = float(getattr(x, "created_ts", 0) or 0)
        except (TypeError, ValueError):
            created = 0.0

        # 按开始戳判会把正在进行的事核验掉（"他已经考完了"是误判）。
        try:
            end_ts = float(getattr(x, "end_ts", 0) or 0)
        except (TypeError, ValueError):
            end_ts = 0.0

        row = {"text": text[:80], "due_ts": due_ts, "evidence": None}

        # 1) 账已经不 open 了：到点提醒过、被撤过、或被手动关掉
        if status and status != "open":
            row["reason"] = "status=" + status
            row["detail"] = "账本状态已不是 open"
            dropped.append(row)
            continue

        repeat = str(getattr(x, "repeat", "") or "").strip()
        # 2) 到期时间已经过去（周期账不按这一条判：weekly 的下周还会再来）
        check_point = end_ts or due_ts
        if check_point and check_point <= now and not repeat and check_overdue:
            row["reason"] = "overdue"
            row["detail"] = "到期时间早于现在 %.0f 分钟" % ((now - check_point) / 60.0)
            dropped.append(row)
            continue

        # 3) 他本人后来明确说过这件事已经完了 / 取消了
        ev = _completion_evidence(text, item_keywords(text), rows,
                                  since=created - 60.0 if created else 0.0)
        if ev is not None:
            row["reason"] = "said_done"
            row["detail"] = "他在 %s 说过：%s" % (
                time.strftime("%m-%d %H:%M", time.localtime(ev["ts"])),
                ev["said"])
            row["evidence"] = ev
            dropped.append(row)
            continue

        kept.append(x)

    return kept, dropped


def record(path: str, day: str, dropped: Sequence[Dict[str, Any]]) -> None:
    """把剔掉的理由落一行审计，方便事后查「为什么今早没念这条」。
"""
    if not dropped or not path:
        return
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({
                "ts": time.time(),
                "at": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime()),
                "day": day,
                "kept": None,
                "dropped": list(dropped),
            }, ensure_ascii=False) + "\n")
    except OSError:
        pass
