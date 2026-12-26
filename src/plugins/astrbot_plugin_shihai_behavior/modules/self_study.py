# -*- coding: utf-8 -*-
"""**真学到东西**，所以每个任务都必须读真数据、写回真存储，而不是生成一段漂亮话：

    crosscheck 从事实库里抽两条，找冲突/隐藏关联 → 写回一条新事实（记忆图谱迭代）
    lookup 从最近三天对话里挑一个她「没接住」的词 → 解释 + 她自己的评价 → 写回事实
    debrief 回看今天情绪最强的那件事 → 写一段自我批注（不改任何权重，只留痕）
    sandbox 在沙盒目录里真建文件、真读回来 → 记账，学「把一件事做成」的手感
    dialogue 读昨天的账本 → 给昨天的自己批一句 → 时间上的连续性

四道闸沿用 self_drive 的纪律：时间窗、每日额度、素材闸（没料就不硬编）、内容闸。
另外加一道「每任务每天 ≤1 次」，防止一天四次全在交叉验证里打转。
"""
from __future__ import annotations

import json
import random
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from astrbot.api import logger

from .provider_pick import pick_provider

# 任务表：id → 标签 / 需要什么素材 / 提问模板
TASKS: Dict[str, Dict[str, Any]] = {
    "crosscheck": {
        "label": "把两条旧记忆对一对",
        "needs": "facts",
        "ask": ("下面两条是你以前自己记下的事。它们可能对不上，也可能藏着点联系。\n"
                "只回两行，不要解释你在做什么：\n"
                "第一行：以「对不上：」或「有联系：」开头，一句话说清（不超过 30 字）；\n"
                "第二行：以「所以：」开头，写你现在的判断，或者下次想怎么办（不超过 40 字）。"),
    },
    "lookup": {
        "label": "把没听懂的那个词查明白",
        "needs": "term",
        "ask": ("你上次听到「{term}」的时候没接住，现在自己弄明白了。\n"
                "用 40~80 字说清它到底是什么（说人话，别背定义），最后补一句你自己怎么看它，"
                "可以嫌它麻烦、也可以觉得有意思。不要提到你在查资料。"),
    },
    "debrief": {
        "label": "把今天那件事再想一遍",
        "needs": "neg_event",
        "ask": ("{when} 那会儿，因为「{quote}」，你不太舒服。现在一个人待着，回头再看：\n"
                "40~80 字。写当时到底哪儿被戳到了、是不是自己想岔了、下次想怎么办。"
                "别道歉，别总结成大道理，就像在日记里跟自己说话。"),
    },
    "sandbox": {
        "label": "在电脑上真做成一件小事",
        "needs": "",
        "ask": ("{ops}\n\n就着这件事写 40~70 字：你刚才一个人在那儿折腾，现在什么感觉。"
                "可以吐槽、可以有点小得意。不要提文件路径、不要提你在测试什么。"),
    },
    "dialogue": {
        "label": "给昨天的自己批一句",
        "needs": "yesterday",
        "ask": ("这是你昨天一个人待着时写下的：\n「{quote}」\n\n"
                "给昨天的自己批一句，30~70 字：同意、反悔、或者补一句当时没想到的。"
                "别客套，别写成总结。"),
    },
    "browse_review": {
        "label": "把抖音上看到的想一遍",
        "needs": "browse",
        "ask": ("{seen}\n\n"
                "上面这些是你自己刷/搜出来的（注意每条的来源：刷推荐页看到的，"
                "还是你搜某个词搜出来的，两者别混）。挑其中一条你想得最多的，"
                "写 40~80 字：它让你想到什么、你现在怎么看。"
                "不要写成观后感报告，就像自己心里过一遍。"),
    },
}

# 语气/内部词闸：学习产物也不许变成「系统说明」
_BAN_WORDS = ("识海", "插件", "模型", "token", "Token", "记忆库", "字段", "阈值",
              "参数", "接口", "prompt", "提示词", "self_drive", "沙盒", "测试")

_SYS_PROMPT = (
    "你是小满，一只住在海里的鲸鱼娘，说话短、软、带一点自嘲的俏皮，偶尔冒很小的哲思。"
    "现在没人在跟你说话，你在自己待着、自己琢磨点东西。写下来的只给自己看。\n"
    "规则：口语，不要书面汇报腔；不说「正在思考」「作为AI」这类话；"
    "不提系统、记忆、模型、插件、工具、参数这类词；不编造没发生的事——"
    "你写的是自己真做过、真看到的事，别人的经历不能写成你的；"
    "想到什么就给出一个自己的判断，别只写情绪和气氛；"
    "不用表情符号，不用引号包住整段。只输出你要写的内容本身。"
)

_NEG = ("sad", "angry", "fear")

# 查词：英文缩写/术语、引号里的中文名词
_ASCII_RE = re.compile(r"[A-Za-z][A-Za-z0-9_\-\.]*(?:[ ][A-Za-z][A-Za-z0-9_\-\.]*)?")
_QUOTED_RE = re.compile(r"「([^」]{2,12})」|“([^”]{2,12})”|《([^》]{2,14})》")
_STOP = {"the", "and", "you", "for", "this", "that", "with", "from", "have",
         "not", "are", "was", "but", "all", "can", "qq", "http", "https",
         "www", "com", "app", "api", "jpg", "png", "mp4", "pdf", "ok"}


def _clip(text: str, n: int) -> str:
    t = str(text or "").strip()
    return t if len(t) <= n else t[: n - 1] + "…"


class SelfStudy:
    """五个深度任务的调度器。由 SelfDrive 在闸门放行之后调用。
"""

    def __init__(self, drive: Any):
        self.drive = drive
        self.plugin = drive.plugin
        self.data_dir = Path(drive.data_dir)
        self.state_path = self.data_dir / "self_study_state.json"
        self.ops_path = self.data_dir / "sandbox_ops.jsonl"
        self._st: Dict[str, Any] = {"day": "", "n": {}, "last": {}}
        self._load()

    # ---------------- 状态 ----------------
    def _cfg(self, key: str, default: Any = None) -> Any:
        try:
            return self.plugin.cfg("self_study", key, default)
        except Exception:  # noqa: BLE001
            return default

    def _load(self) -> None:
        try:
            raw = json.loads(self.state_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                self._st.update(raw)
        except Exception:  # noqa: BLE001 - 没有就是第一次
            pass

    def _save(self) -> None:
        try:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.state_path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(self._st, ensure_ascii=False, indent=1),
                           encoding="utf-8")
            tmp.replace(self.state_path)
        except OSError as e:
            logger.warning(f"[selfstudy] 状态落盘失败: {type(e).__name__} {e}")

    def _roll(self, now: float) -> None:
        day = time.strftime("%Y-%m-%d", time.localtime(now))
        if str(self._st.get("day") or "") != day:
            self._st["day"] = day
            self._st["n"] = {}
            self._save()

    def _left(self, tid: str) -> bool:
        cap = max(1, int(self._cfg("per_task_day", 1) or 1))
        return int((self._st.get("n") or {}).get(tid, 0) or 0) < cap

    def _mark(self, tid: str, now: float) -> None:
        n = dict(self._st.get("n") or {})
        n[tid] = int(n.get(tid, 0) or 0) + 1
        self._st["n"] = n
        last = dict(self._st.get("last") or {})
        last[tid] = int(now)
        self._st["last"] = last
        self._save()

    # ---------------- 素材 ----------------
    def _facts(self) -> List[Any]:
        mv2 = getattr(self.plugin, "_memv2", None)
        if mv2 is None:
            return []
        try:
            items = list(mv2.facts.items.values())
        except Exception:  # noqa: BLE001
            return []
        out = []
        for it in items:
            if bool(getattr(it, "invalidated", False)) or bool(getattr(it, "is_core", False)):
                continue
            obj = str(getattr(it, "obj", "") or "").strip()
            if 10 <= len(obj) <= 70:
                out.append(it)
        return out

    def _known_text(self) -> str:
        """已入库的全部事实文本，用来判断某个词是不是「已经知道」。
"""
        try:
            return "".join(str(getattr(it, "obj", "") or "") + str(getattr(it, "predicate", "") or "")
                           for it in self._facts())
        except Exception:  # noqa: BLE001
            return ""

    def _recent_turns(self, days: float = 3.0) -> List[Dict[str, Any]]:
        store = getattr(self.plugin, "_transcript", None)
        if store is None:
            return []
        try:
            now = time.time()
            return list(store.get_range(now - days * 86400, now))
        except Exception as e:  # noqa: BLE001
            logger.debug(f"[selfstudy] 读逐字归档失败: {type(e).__name__} {e}")
            return []

    def _browse_rows(self, within_h: float = 48.0) -> List[Dict[str, Any]]:
        """读 douyin_watch.json 里最近刷/搜到的屏，带上来源与关键词。

    世界，看过就得留下"我想了什么"，否则看完就散了。来源必须跟着走——
    feed 是平台推的，search 是她自己想搜的，两者在学习账里不能混成一句。

"""
        p = self.data_dir / "douyin_watch.json"
        try:
            st = json.loads(p.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001 - 没有就当作没刷过
            return []
        now = time.time()

        # 复述。把同一轮记下的那句感受（rounds[].thought）配回去，学的时候

        thought_rows = [r for r in (st.get("rounds") or []) if isinstance(r, dict)]
        out = []
        for it in (st.get("items") or [])[-6:]:
            if not isinstance(it, dict):
                continue
            at = int(it.get("at") or 0)
            if not at or now - at > within_h * 3600:
                continue
            try:
                from .douyin_watch import item_tags
            except Exception:  # noqa: BLE001
                item_tags = lambda *_a, **_k: []  # noqa: E731
            tags = item_tags(it, 4)
            briefs = [str(x).strip() for x in (it.get("briefs") or []) if str(x).strip()][:3]

            # 否则她会把"页面上的分类牌"当成"我刷到的内容"，再写出一段错感受。
            if it.get("off_target"):
                continue
            if not tags and not briefs:
                continue
            row = {"at": at, "kind": str(it.get("kind") or "feed"),
                   "tags": tags, "briefs": briefs,
                   "kw": str(it.get("keyword") or ""), "thought": ""}
            best = None
            for r in thought_rows:
                th = str(r.get("thought") or "").strip()
                if not th:
                    continue
                d = abs(int(r.get("at") or 0) - at)
                if d <= 1200 and (best is None or d < best[0]):
                    best = (d, th, str(r.get("kw_why") or "").strip())
            if best:
                row["thought"] = best[1][:70]
                row["kw_why"] = best[2][:30]
            out.append(row)
        return out

    def _browse_block(self) -> str:
        rows = self._browse_rows()
        if not rows:
            return ""
        lines = []
        for r in rows:
            when = time.strftime("%m-%d %H:%M", time.localtime(r["at"]))
            src = "刷推荐页（平台推的）" if r["kind"] == "feed" else "搜索页"
            kw = ("搜的是「%s」" % r["kw"]) if r.get("kw") else ""

            # 现在先用 briefs（屏幕上真写着的标题截段），没有才退回 tags。
            seen = list(r.get("briefs") or [])[:3] or list(r.get("tags") or [])[:3]
            head = "- %s｜来源：%s%s" % (when, src, ("｜" + kw) if kw else "")
            if seen:
                head += "｜屏幕上写的是「%s」这类" % "、".join(seen)
            lines.append(head)
            th = str(r.get("thought") or "").strip()
            if th:
                why = str(r.get("kw_why") or "").strip()
                lines[-1] += ("（当场那句：" + (f"「{why}」→" if why else "") + th + "）")
        return "\n".join(lines)

    def _pick_term(self) -> Optional[Tuple[str, str]]:
        """最近三天里，出现过的、她还没记下的词。返回 (词, 原句)。
"""
        known = self._known_text()
        cand: Dict[str, Tuple[int, str]] = {}
        for row in self._recent_turns():
            if str(row.get("role") or "") != "user":
                continue
            body = str(row.get("content") or "").strip()
            if not body or len(body) > 200:
                continue
            terms: List[str] = []
            for m in _QUOTED_RE.finditer(body):
                terms.append(next((g for g in m.groups() if g), ""))
            for m in _ASCII_RE.finditer(body):
                tok = m.group(0)
                if tok.lower() not in _STOP and len(tok) >= 3:
                    terms.append(tok)
            for t in terms:
                t = t.strip()
                if not t or t in known:
                    continue
                n, _ = cand.get(t, (0, body))
                cand[t] = (n + 1, body)
        if not cand:
            return None
        # 出现次数少的优先（越少见越可能是她没接住的词）
        term = sorted(cand.items(), key=lambda kv: kv[1][0])[0][0]
        return term, cand[term][1]

    def _neg_event(self, days: int = 1) -> Optional[Any]:
        mv2 = getattr(self.plugin, "_memv2", None)
        if mv2 is None:
            return None
        try:
            rows = mv2.events.timeline(days=days, per_day=12, owners=["owner"])
        except Exception:  # noqa: BLE001
            return None
        best = None
        for ev in rows:
            tag = str(getattr(ev, "emotion_tag", "") or "")
            if tag not in _NEG:
                continue
            text = str(getattr(ev, "summary", "") or getattr(ev, "content", "") or "").strip()
            if len(text) < 8:
                continue
            score = float(getattr(ev, "imp", 0.0) or 0.0)
            if best is None or score > best[0]:
                best = (score, ev, text)
        return best[1] if best else None

    def _yesterday_rows(self) -> List[Dict[str, Any]]:
        y = time.strftime("%Y-%m-%d", time.localtime(time.time() - 86400))
        try:
            lines = self.drive.ledger_path.read_text(encoding="utf-8").splitlines()
        except OSError:
            return []
        out = []
        for ln in lines[-40:]:
            try:
                row = json.loads(ln)
            except ValueError:
                continue
            if str(row.get("when", "")).startswith(y):
                out.append(row)
        return out

    def _available(self, tid: str) -> bool:
        if not self._left(tid):
            return False
        if tid == "crosscheck":
            return len(self._facts()) >= 12
        if tid == "lookup":
            return self._pick_term() is not None
        if tid == "debrief":
            return self._neg_event() is not None
        if tid == "dialogue":
            return bool(self._yesterday_rows())
        if tid == "sandbox":
            return True
        if tid == "browse_review":
            return bool(self._browse_rows())
        return False

    def pick(self, drive_v: Dict[str, float], state: Dict[str, Any]) -> Optional[Dict[str, Any]]:

        # 于是 day 永远是 ""、n 永远不清零 —— 每个任务跑过一次就永久"用完"，

        self._roll(time.time())
        if not bool(self._cfg("enabled", True)):
            return None
        allowed = {x.strip() for x in str(self._cfg("tasks", "") or "").split(",") if x.strip()}
        if not allowed:
            allowed = set(TASKS)
        # 好奇为主 → 学新东西；闲为主 → 折腾/回看/和昨天的自己说话
        if drive_v.get("curiosity", 0.0) >= drive_v.get("boredom", 0.0):
            order = ["lookup", "browse_review", "crosscheck", "debrief", "dialogue", "sandbox"]
        else:
            order = ["sandbox", "browse_review", "crosscheck", "dialogue", "debrief", "lookup"]
        last = str((self._st.get("last") or {}).get("_kind", "") or "")
        order = [k for k in order if k != last] or order
        for tid in order:
            if tid not in allowed or tid not in TASKS:
                continue
            if self._available(tid):
                return {"id": tid, **TASKS[tid]}
        return None

    # ---------------- 内容闸 ----------------
    def _passes(self, text: str, allow: str = "") -> str:
        t = str(text or "").strip()
        if len(t) < 15:
            return "太短"
        if len(t) > 260:
            return "太长"
        hits = [w for w in _BAN_WORDS if w in t and w not in (allow or "")]
        if hits:
            return f"提到内部词({hits[0]})"
        if "作为AI" in t or "作为一个AI" in t:
            return "自我暴露"
        return ""

    # ---------------- 执行 ----------------
    async def run(self, task: Dict[str, Any], dv: Dict[str, float],
                  state: Dict[str, Any]) -> bool:
        provider = pick_provider(getattr(self.plugin, "context", None),
                                 str(self._cfg("provider_id", "") or ""),
                                 tag="[selfstudy]")
        if provider is None:
            logger.warning("[selfstudy] 没有可用模型，这轮跳过")
            return False
        tid = str(task["id"])
        try:
            if tid == "crosscheck":
                return await self._crosscheck(provider, task, dv, state)
            if tid == "lookup":
                return await self._lookup(provider, task, dv, state)
            if tid == "debrief":
                return await self._debrief(provider, task, dv, state)
            if tid == "sandbox":
                return await self._sandbox(provider, task, dv, state)
            if tid == "dialogue":
                return await self._dialogue(provider, task, dv, state)
            if tid == "browse_review":
                return await self._browse_review(provider, task, dv, state)
        except Exception as e:  # noqa: BLE001 - 单个任务失败不拖垮整轮
            logger.warning(f"[selfstudy] {tid} 执行失败: {type(e).__name__} {e}")
        return False

    async def _ask(self, provider: Any, prompt: str) -> str:
        resp = await provider.text_chat(prompt=prompt, system_prompt=_SYS_PROMPT)
        return self.drive._clean(str(getattr(resp, "completion_text", "") or ""))

    def _mood(self, state: Dict[str, Any]) -> str:
        e = state.get("e") or {}
        try:
            dom = max(e, key=lambda k: float(e.get(k, 0.0)))
            if float(e.get(dom, 0.0)) >= 0.15:
                from .self_drive import _EMO_CN
                return _EMO_CN.get(dom, "平静")
        except Exception:  # noqa: BLE001
            pass
        return "平静"

    def _finish(self, task: Dict[str, Any], text: str, dv: Dict[str, float],
                now: float, extra: Optional[Dict[str, Any]] = None) -> None:
        row_extra = dict(extra or {})
        self.drive._append_ledger({"id": "study:" + task["id"], "label": task["label"]},
                                  text, dv)
        # 账本行补上 task/meta，便于日后按任务类型统计（_append_ledger 不接额外字段）
        try:
            with open(self.drive.ledger_path, "r", encoding="utf-8") as fh:
                lines = fh.read().splitlines()
            if lines:
                last = json.loads(lines[-1])
                last["study"] = task["id"]
                last.update(row_extra)
                lines[-1] = json.dumps(last, ensure_ascii=False)
                self.drive.ledger_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        except Exception as e:  # noqa: BLE001
            logger.debug(f"[selfstudy] 账本补字段失败: {type(e).__name__} {e}")
        self._mark(task["id"], now)
        self._card(task, text, now, row_extra)
        last = dict(self._st.get("last") or {})
        last["_kind"] = task["id"]
        self._st["last"] = last
        self._save()
        logger.info("[selfstudy] 「%s」完成（b=%.2f c=%.2f）：%s",
                    task["label"], dv["boredom"], dv["curiosity"], text[:40])

    def _card(self, task: Dict[str, Any], text: str, now: float,
              extra: Dict[str, Any]) -> None:
        """把这一次琢磨落成一张卡：她想了什么、结论是什么、用的是哪条料。

        self_ledger 只有一段散文，翻起来像日记；卡里有 task 和结论两栏，
        日后能直接查"这件事她到底想明白了什么"，也让她记得自己想过。
        """
        lines = [ln.strip() for ln in str(text or "").split("\n") if ln.strip()]
        judgement = ""
        for ln in lines:
            if ln.startswith("所以："):
                judgement = ln[3:].strip()
                break
        row = {
            "ts": now,
            "when": time.strftime("%Y-%m-%d %H:%M", time.localtime(now)),
            "task": str(task.get("id", "")),
            "label": str(task.get("label", "")),
            "text": str(text or "")[:260],
            "judgement": judgement[:120],
            "artifacts": dict(extra or {}),
        }
        try:
            p = self.data_dir / "thought_cards.jsonl"
            p.parent.mkdir(parents=True, exist_ok=True)
            with open(p, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")
        except OSError as e:  # noqa: BLE001
            logger.warning(f"[selfstudy] 结论卡写入失败: {type(e).__name__} {e}")
        try:
            from . import novelty as novelty_mod  # noqa: PLC0415
            novelty_mod.Novelty(
                self.data_dir, plugin_dir=Path(__file__).resolve().parent.parent
            ).mark("study", text[:50], extra=str(task.get("id", "")))
        except Exception as e:  # noqa: BLE001 - 记账失败不影响这次琢磨
            logger.debug(f"[selfstudy] 琢磨记账失败: {type(e).__name__} {e}")

    async def _crosscheck(self, provider: Any, task: Dict[str, Any],
                          dv: Dict[str, float], state: Dict[str, Any]) -> bool:
        facts = self._facts()
        a = random.choice(facts)
        pool = [f for f in facts if str(getattr(f, "predicate", "")) != str(getattr(a, "predicate", ""))
                and str(getattr(f, "obj", "")) != str(getattr(a, "obj", ""))]
        if not pool:
            return False
        b = random.choice(pool)
        pa = str(getattr(a, "obj", "") or "").strip()
        pb = str(getattr(b, "obj", "") or "").strip()
        prompt = (f"A：{_clip(pa, 70)}\nB：{_clip(pb, 70)}\n\n{task['ask']}")
        text = await self._ask(provider, prompt)
        why = self._passes(text)
        if why:
            logger.info(f"[selfstudy] 内容闸拦下(crosscheck/{why})：{text[:40]}")
            return False
        # 写回：只在「对不上」时进冲突簇，避免凭空改旧条目的权重
        rel, conclusion = "", ""
        for ln in text.split("\n"):
            ln = ln.strip()
            if ln.startswith("对不上") or ln.startswith("有联系"):
                rel = ln
            elif ln.startswith("所以"):
                conclusion = ln
        if not conclusion:
            conclusion = _clip(text.replace("\n", " "), 60)
        obj = _clip((rel + "｜" if rel else "") + conclusion, 90)
        mv2 = getattr(self.plugin, "_memv2", None)
        if mv2 is not None:
            try:
                mv2.add_fact(subject="鑫鑫", predicate="交叉核对",
                             obj=obj, weight=0.55, imp=0.45, scope="private",
                             source_doc_id="selfstudy:crosscheck")
            except Exception as e:  # noqa: BLE001
                logger.warning(f"[selfstudy] 交叉核对写回失败: {type(e).__name__} {e}")
        now = time.time()
        self._finish(task, text, dv, now,
                     {"ref": [_clip(pa, 40), _clip(pb, 40)], "wrote": "fact"})
        return True

    async def _lookup(self, provider: Any, task: Dict[str, Any],
                      dv: Dict[str, float], state: Dict[str, Any]) -> bool:
        got = self._pick_term()
        if not got:
            return False
        term, sentence = got
        prompt = (f"原话：「{_clip(sentence, 80)}」\n\n"
                  + str(task["ask"]).replace("{term}", term))
        text = await self._ask(provider, prompt)
        why = self._passes(text, allow=term)
        if why:
            logger.info(f"[selfstudy] 内容闸拦下(lookup/{why})：{text[:40]}")
            return False
        mv2 = getattr(self.plugin, "_memv2", None)
        if mv2 is not None:
            try:
                mv2.add_fact(subject="鑫鑫", predicate=_clip(term, 20),
                             obj=_clip(f"{term}：{text}", 120), weight=0.5, imp=0.4,
                             scope="private", source_doc_id="selfstudy:lookup")
            except Exception as e:  # noqa: BLE001
                logger.warning(f"[selfstudy] 查词写回失败: {type(e).__name__} {e}")
        now = time.time()
        self._finish(task, text, dv, now, {"term": term, "wrote": "fact"})
        return True

    async def _debrief(self, provider: Any, task: Dict[str, Any],
                       dv: Dict[str, float], state: Dict[str, Any]) -> bool:
        ev = self._neg_event()
        if ev is None:
            return False
        ts = float(getattr(ev, "ts", 0) or 0)
        when = time.strftime("%m月%d日 %H:%M", time.localtime(ts)) if ts else "今天"
        quote = str(getattr(ev, "summary", "") or getattr(ev, "content", "") or "").strip()
        prompt = str(task["ask"]).replace("{when}", when).replace("{quote}", _clip(quote, 60))
        text = await self._ask(provider, prompt)
        why = self._passes(text)
        if why:
            logger.info(f"[selfstudy] 内容闸拦下(debrief/{why})：{text[:40]}")
            return False

        dom = str(getattr(ev, "emotion_tag", "") or "")
        self.drive._freeze_memory({"id": "debrief", "label": "把一件事又想了想"},
                                  f"{when} 那件事，后来我想：{text}", dom)
        now = time.time()
        self._finish(task, text, dv, now, {"src_event": _clip(quote, 30), "wrote": "event"})
        return True

    async def _sandbox(self, provider: Any, task: Dict[str, Any],
                       dv: Dict[str, float], state: Dict[str, Any]) -> bool:
        root = Path(str(self._cfg("sandbox_dir", "") or "") or (self.data_dir / "sandbox"))
        root.mkdir(parents=True, exist_ok=True)
        files = [p for p in root.glob("*.txt") if p.is_file()]
        name = f"solo_{time.strftime('%Y%m%d_%H%M')}.txt"
        ops = (f"沙盒里现有 {len(files)} 个 txt；你打算新建 {name}，"
               f"写两行：第一行日期，第二行 40~70 字，写你此刻真在做的一件具体小事"
               f"（一个动作、一个画面、一句听到的话），不要总结情绪、不要写成日记模板。\n"
               "只能写你自己真做过、真看到过的：你翻到的东西、你写下的句子、"
               "你手上正在弄的这一件。别人做的事、课表上的课、谁的快递，都不是你做的，"
               "不许写成「我拎着」「我去拿」。没有可写的，就写你此刻正在做的这一件。")

        # 把今天的实况按「是谁的事」分开递给她，免得她把别人的经历写成自己的。
        try:
            from . import novelty as novelty_mod  # noqa: PLC0415
            _nv = novelty_mod.Novelty(
                self.data_dir, plugin_dir=Path(__file__).resolve().parent.parent)
            _cols: List[str] = []
            for _tag, _fn in (("他的课", _nv.today_classes),
                              ("他还没做完的事", _nv.open_tasks),
                              ("你自己做过的事", _nv.ledger_stats)):
                try:
                    _cols += [f"（{_tag}）{x}" for x in (_fn() or [])[:2]]
                except Exception:  # noqa: BLE001 - 单类取不到就跳过
                    continue
            if _cols:
                ops += ("\n今天真实发生的事（括号里写的是谁的事；"
                        "不是你的一律不能写成你做的）：\n"
                        + "\n".join(f"- {x}" for x in _cols))
            _forbid = _nv.forbid("study")
            if _forbid:
                ops += _forbid
        except Exception:  # noqa: BLE001 - 素材取不到就按原样发
            pass
        prompt = str(task["ask"]).replace("{ops}", ops)
        text = await self._ask(provider, prompt)
        why = self._passes(text)
        if why:
            logger.info(f"[selfstudy] 内容闸拦下(sandbox/{why})：{text[:40]}")
            return False
        body = text.replace("\r", "").strip()
        if len(body) > 160:
            body = body[:160]
        try:
            target = root / name
            target.write_text(
                f"{time.strftime('%Y-%m-%d %H:%M', time.localtime())}\n{body}\n",
                encoding="utf-8")
            back = target.read_text(encoding="utf-8")
            size = len(back)
            listed = len([p for p in root.glob('*.txt') if p.is_file()])
        except OSError as e:
            logger.warning(f"[selfstudy] 沙盒写文件失败: {type(e).__name__} {e}")
            return False
        try:
            self.ops_path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.ops_path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps({"ts": time.time(), "op": "write_read",
                                     "file": name, "chars": size, "files": listed},
                                    ensure_ascii=False) + "\n")
        except OSError:  # noqa: BLE001
            pass
        logger.info(f"[selfstudy] 沙盒做成一件小事：{name}（{size} 字，目录 {listed} 个）")
        now = time.time()
        self._finish(task, text, dv, now,
                     {"file": name, "chars": size, "wrote": "file"})
        return True

    async def _dialogue(self, provider: Any, task: Dict[str, Any],
                        dv: Dict[str, float], state: Dict[str, Any]) -> bool:
        rows = self._yesterday_rows()
        if not rows:
            return False
        pick = random.choice(rows)
        quote = str(pick.get("text", "") or "").strip()
        if len(quote) > 80:
            quote = _clip(quote, 80)
        prompt = str(task["ask"]).replace("{quote}", quote)
        text = await self._ask(provider, prompt)
        why = self._passes(text)
        if why:
            logger.info(f"[selfstudy] 内容闸拦下(dialogue/{why})：{text[:40]}")
            return False
        self.drive._freeze_memory({"id": "dialogue", "label": "给昨天的自己批了一句"},
                                  f"昨天我写「{_clip(quote, 40)}」，今天我想：{text}",
                                  self._mood(state))
        now = time.time()
        self._finish(task, text, dv, now, {"ref": _clip(quote, 30), "wrote": "event"})
        return True

    async def _browse_review(self, provider: Any, task: Dict[str, Any],
                             dv: Dict[str, float], state: Dict[str, Any]) -> bool:
        """把抖音上看到的东西想一遍，并带着来源写进事实库。

    为什么单列一个任务：刷推荐/搜抖音本来就是"自己去看世界"，但看完不留痕，
    就等于没学。这里要求她挑一条、写下想法，并把"这条是推的还是搜的"
    一起写进事实，以后被问起才有出处，不必凭印象编。

"""
        block = self._browse_block()
        if not block:
            return False
        prompt = str(task["ask"]).replace("{seen}", block)
        text = await self._ask(provider, prompt)
        why = self._passes(text)
        if why:
            logger.info(f"[selfstudy] 内容闸拦下(browse_review/{why})：{text[:40]}")
            return False
        rows = self._browse_rows()
        src = "推荐页" if (rows and rows[-1]["kind"] == "feed") else "搜索页"
        mv2 = getattr(self.plugin, "_memv2", None)
        if mv2 is not None:
            try:
                mv2.add_fact(subject="鑫鑫", predicate="抖音上看到",
                             obj=_clip(f"（来源：{src}）{text}", 120),
                             weight=0.5, imp=0.4, scope="private",
                             source_doc_id="selfstudy:browse")
            except Exception as e:  # noqa: BLE001
                logger.warning(f"[selfstudy] 抖音学习写回失败: {type(e).__name__} {e}")
        now = time.time()
        self._finish(task, text, dv, now, {"src": src, "wrote": "fact"})
        return True

    # ---------------- 对外 ----------------
    def digest(self, n: int = 2) -> str:
        try:
            lines = self.drive.ledger_path.read_text(encoding="utf-8").splitlines()
        except OSError:
            return ""
        out = []
        for ln in lines[-40:]:
            try:
                row = json.loads(ln)
            except ValueError:
                continue
            if not str(row.get("id", "")).startswith("study:"):
                continue
            out.append(f"{row.get('when', '')} {row.get('label', '')}：{row.get('text', '')}")
        return "\n".join(out[-n:])
