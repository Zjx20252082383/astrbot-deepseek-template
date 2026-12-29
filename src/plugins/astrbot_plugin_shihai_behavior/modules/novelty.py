# -*- coding: utf-8 -*-
""""画过一只橘猫之后画画都画橘猫，唱过晴天就让她唱什么都唱晴天"；
    "说好了要发什么，结果最后又不按说好的"；
    "全都是在既有历史对话随便用 LLM 应付一个当下的产物"。

病根在 behavior/main.py 的 `_generate`：system 只拼了
    时钟 + 人格 + 来由 + 意图包（记忆/情绪） + 最近对话 + 3 条语录
也就是**她所有产物的原料只有一口锅：自己的历史**。这里补三道闸：

    1) 反重复：recent_artifacts.json 记近 14 天的主题；生成前给"别再重复"
    的清单，生成后用相似度判重（判重命中就当作这条不成立）。
    2) 外部素材池：课表、未完成待办、账本统计——不是从聊天记录里取的料。

纪律：只读写自己的 json；任何解析失败一律返回"没有"，绝不抛异常挡住主链路。
"""
from __future__ import annotations

import difflib
import glob
import json
import os
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

ARTIFACTS_FILE = "recent_artifacts.json"
KEEP_DAYS = 14


def _norm(text: Any) -> str:
    return re.sub(r"[^\w\u4e00-\u9fff]+", "", str(text or "").lower())


def _sim(a: Any, b: Any) -> float:
    na, nb = _norm(a), _norm(b)
    if not na or not nb:
        return 0.0
    return difflib.SequenceMatcher(None, na, nb).ratio()


def _day_cut(ts: float, days: int) -> float:
    return float(ts) - days * 86400.0


class Novelty:
    """三道闸的唯一入口。data_dir 传 plugin_data/shihai 目录。
"""

    def __init__(self, data_dir: Any, plugin_dir: Any = None) -> None:
        self.data_dir = Path(data_dir)
        self.plugin_dir = Path(plugin_dir) if plugin_dir else None
        self.path = self.data_dir / ARTIFACTS_FILE
        self._cache: Optional[Dict[str, Any]] = None

    # ---------------- 账本 ----------------

    def _load(self) -> Dict[str, Any]:
        if self._cache is not None:
            return self._cache
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                raw = {}
        except (OSError, ValueError):
            raw = {}
        raw.setdefault("items", {})
        self._cache = raw
        return raw

    def _save(self) -> None:
        try:
            self.data_dir.mkdir(parents=True, exist_ok=True)
            self.path.write_text(
                json.dumps(self._cache or {"items": {}}, ensure_ascii=False),
                encoding="utf-8")
        except OSError:
            pass

    def _gc(self, items: Dict[str, List[Dict[str, Any]]], days: int = KEEP_DAYS) -> None:
        cut = _day_cut(time.time(), days)
        for kind, rows in list(items.items()):
            if str(kind) == "sing_ban":
                # 禁唱名单不过期：鑫鑫亲手否掉的歌（如非原唱版《晴天》）不该 14 天后
                # 又被她的候选清单捡回来。
                items[kind] = rows[-40:]
                continue
            kept = [r for r in rows if float(r.get("t", 0) or 0) >= cut]
            items[kind] = kept[-40:]

    def mark(self, kind: str, key: str, extra: str = "") -> None:
        """记一笔"做过什么"。key 用主题本身（画面描述 / 歌名 / 说说明题 / 做的事）。
"""
        k = str(key or "").strip()
        if not k:
            return
        raw = self._load()
        items = raw.setdefault("items", {})
        items.setdefault(str(kind), []).append(
            {"k": k[:80], "e": str(extra or "")[:60], "t": time.time()})
        if len(items[str(kind)]) > 60:
            items[str(kind)] = items[str(kind)][-60:]
        self._gc(items)
        self._save()

    def recent(self, kind: str, days: int = KEEP_DAYS) -> List[str]:
        raw = self._load()
        cut = _day_cut(time.time(), days)
        rows = (raw.get("items") or {}).get(str(kind)) or []
        keys = [str(r.get("k", "")) for r in rows if float(r.get("t", 0) or 0) >= cut]
        return [k for k in keys if k]

    def forbid(self, kind: str, days: int = KEEP_DAYS, limit: int = 8) -> str:
        """生成前的"别再重复"提示块。没有记录就返回空串。
"""
        keys = self.recent(kind, days)[-limit:]
        if not keys:
            return ""
        joined = "；".join(keys)
        return ("\n【别再重复】（下面这些是你最近真的做过/画过/唱过的，"
                "这次必须换一个主题、换一个对象、换一个由头；"
                "确实要重复也要能说出一个和上次不同的、具体的理由）：\n"
                f"- {joined}\n")

    def dup(self, kind: str, text: str, days: int = KEEP_DAYS,
            threshold: float = 0.55) -> Optional[str]:
        """生成后判重：命中返回最像的那条旧主题，否则 None。
"""
        now = str(text or "")
        for old in self.recent(kind, days):
            if _sim(now, old) >= threshold:
                return old
        return None

    # ---------------- 外部素材池 ----------------

    def today_classes(self) -> List[str]:
        """今天要上的课（来自 schedule.json，与聊天记录无关）。
"""
        if not self.plugin_dir:
            return []
        try:
            raw = json.loads((self.plugin_dir / "schedule.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        meta = raw.get("meta") or {}
        courses = raw.get("courses") or []
        blocks = raw.get("blocks") or {}
        try:
            w1 = time.strptime(str(meta.get("week1_monday")), "%Y-%m-%d")
            w1_ts = time.mktime(w1)
        except (ValueError, TypeError):
            return []
        w1_day = time.localtime(w1_ts).tm_wday  # 0=周一
        now = time.localtime()
        now_day = now.tm_wday
        delta_days = (time.mktime(time.strptime(time.strftime("%Y-%m-%d", now), "%Y-%m-%d"))
                      - time.mktime(time.strptime(time.strftime("%Y-%m-%d", w1), "%Y-%m-%d"))) / 86400.0
        week = int(delta_days // 7) + 1
        hits: List[str] = []
        for c in courses:
            try:
                wd = int(c.get("weekday", 0)) - 1  # 1=周一
                if wd != now_day:
                    continue
                rng = c.get("week_range") or [1, 99]
                if not (int(rng[0]) <= week <= int(rng[1])):
                    continue
                parity = str(c.get("parity") or "all")
                if parity == "even" and week % 2 != 0:
                    continue
                if parity == "odd" and week % 2 == 0:
                    continue
                span = f"{c.get('start')}-{c.get('end')}"
                blk = blocks.get(span) or {}
                label = str(c.get("short") or c.get("name") or "")
                where = str(c.get("location") or "")
                when = (f"{blk.get('start')}-{blk.get('end')}" if blk else "")
                hits.append(" ".join(x for x in (when, label, where) if x).strip())
            except (TypeError, ValueError):
                continue
        return hits[:4]

    def open_tasks(self, limit: int = 3) -> List[str]:
        """今天还没做完的待办（来自 tasks.json）。
"""
        try:
            raw = json.loads((self.data_dir / "tasks.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        rows = raw.get("tasks") or []
        out = []
        for t in rows:
            st = str(t.get("status") or "")
            if st in ("done", "ignored", "expired", "cancelled"):
                continue
            # 快递单独由 express_lines 给（会说成"几件、哪家"），
            # 这里再报一遍"取快递：菜鸟"就是同一件事说两遍。
            if str(t.get("kind") or "") == "express_pickup":
                continue
            title = str(t.get("title") or "").strip()
            if title:
                out.append(title)
        return out[-limit:]

    def ledger_stats(self) -> List[str]:
        """她自己的账本统计（不是对话内容）。
"""
        out: List[str] = []
        try:
            sb = self.data_dir / "sandbox"
            n = len([p for p in sb.glob("*.txt") if p.is_file()]) if sb.is_dir() else 0
            if n:
                out.append(f"沙盒里已经写了 {n} 个 txt")
        except OSError:
            pass
        return out

    def express_lines(self, limit: int = 2) -> List[str]:
        """今天真发生过的取件事实（读 tasks.json，不是聊天记录）。

        为什么要单独给这两句：她刷到"取完三个快递"这种事后只能凭感觉接一句
        "有点想家"——因为手里没有"取了几件、哪家、取完还是没取"这一层。
        给她真事实，情绪才有落点。

        已取的那条按 completed_at 判断是不是今天；还没取的给件数和快递公司。
        """
        try:
            raw = json.loads((self.data_dir / "tasks.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        rows = raw.get("tasks") or []
        today = time.strftime("%Y-%m-%d")
        picked: List[str] = []
        waiting: List[str] = []
        for t in rows:
            try:
                if str(t.get("kind") or "") != "express_pickup":
                    continue
                st = str(t.get("status") or "")
                name = str(t.get("title") or "").replace("取快递：", "").strip() or "快递"
                if st == "archived" or st == "done":
                    at = float(t.get("completed_at") or t.get("updated_at") or 0)
                    if not at:
                        continue
                    if time.strftime("%Y-%m-%d", time.localtime(at)) == today:
                        picked.append(name)
                elif st in ("pending_confirm", "awaiting_confirm", "planned",
                            "reminded", "deferred"):
                    waiting.append(name)
            except (TypeError, ValueError):
                continue
        out: List[str] = []
        if picked:
            out.append(f"今天已经取了 {len(picked)} 件快递（{'、'.join(picked[:4])}）")
        if waiting:
            out.append(f"还有 {len(waiting)} 件快递在驿站等着取（{'、'.join(waiting[:4])}）")
        return out[:limit]

    def pool(self) -> List[str]:
        """外部素材候选：取件事实 / 课表 / 待办 / 账本统计。按可用性给，最多 6 条。
"""
        items: List[str] = []
        try:
            items.extend(self.express_lines())
            items.extend(self.today_classes())
            items.extend(self.open_tasks())
            items.extend(self.ledger_stats())
        except Exception:  # noqa: BLE001 - 素材取不到就当没有
            return []
        return items[:6]

    def pool_block(self) -> str:
        items = self.pool()
        if not items:
            return ""
        return ("\n【今天的实况】（这些不是聊天记录，是今天真在发生的事，"
                "可以从里面挑一件当这次由头）：\n"
                + "\n".join(f"- {x}" for x in items) + "\n")

    # ---------------- 唱过的歌 ----------------

    def _library_titles(self) -> List[str]:
        """伴奏库里的歌名（剥掉下载尾巴和括注版本），去重保序。

        两个目录要一起扫：下载来的和手工放进 cover_library 的，
        少扫一处就有歌进不了她的候选清单——等于导入了也看不见。
        """
        dirs = [self.data_dir.parent / "astrbot_plugin_ai_cover" / "downloads",
                self.data_dir / "cover_library"]
        titles: List[str] = []
        for base in dirs:
            try:
                files = sorted(glob.glob(str(base / "*.mp3")))
            except OSError:
                continue
            for p in files:
                name = os.path.splitext(os.path.basename(p))[0]
                # 下载来的文件有两种尾巴：`_2668397359`（纯数字）和
                # `_00256shB4BZSui`（字母数字混排的资源 ID），都要剥掉。
                name = re.sub(r"_[0-9][0-9A-Za-z]{5,}$", "", name)
                name = re.sub(r"^qq_", "", name, flags=re.I)
                name = re.sub(r"_\d+$", "", name)
                name = re.sub(r"\s*[（(][^）)]*[）)]", "", name).strip()
                if name and name not in titles:
                    titles.append(name)
        return titles

    def songs(self, limit: int = 8, days: int = 7) -> List[str]:
        """这次可以真唱的候选：库里有伴奏、最近没唱过、没被鑫鑫否掉。
"""
        titles = self._library_titles()
        sung = set(self.recent("sing", days))
        banned = set(self.recent("sing_ban", 3650))
        fresh = [t for t in titles if t not in sung and t not in banned]
        return (fresh or [t for t in titles if t not in banned])[:limit]

    def singable(self, limit: int = 20) -> List[str]:
        """库里所有能唱的歌，不管最近唱没唱过。

        专门给"嘴里提到歌名"这类判断用：只要库里有伴奏就算唱得出来。
        最近唱过的那首仍然可以提「想唱」，只是别一天唱三遍——
        那是反重复要管的事，不是"不许提"。
        """
        banned = set(self.recent("sing_ban", 3650))
        return [t for t in self._library_titles() if t not in banned][:limit]

    def songs_block(self) -> str:
        cand = self.songs()
        if not cand:
            return ""
        return ("\n【这次可以唱的歌】（库里有伴奏的，最近没唱过的在列；"
                "只能从这里面挑，或者挑一首你这七天没唱过的）：\n"
                + "、".join(cand) + "\n")

    # ---------------- 承诺一致 ----------------

    def promise_from(self, rows: List[Dict[str, Any]]) -> str:
        """从刚才的对话里，把她自己说过"要发什么"的那句原话取出来。
"""
        keys = ("发条", "发一条", "要发", "说好", "等会儿发", "待会发", "我就发")
        for r in reversed(list(rows or [])):
            if str(r.get("role", "")) != "assistant":
                continue
            body = str(r.get("content", "") or "").replace("\n", " ").strip()
            if not body or len(body) > 160:
                continue
            if any(k in body for k in keys):
                return body
        return ""

    # ---------------- 此刻的现实 ----------------

    def now_class(self, before: int = 45, after: int = 20) -> str:
        """此刻正在上、或马上要上的那节课；对不上就返回空。

    为什么只在这点窗口里给：他嫌她"什么时候都在做同样的事"。课表这条
    素材只有卡在时间上才有意义——上课前四十五分钟内问一句"今天这节难不难"
    像人，半夜三点提课表就像神经。对不上就不给，别让她硬塞。

"""
        now = time.localtime()
        cur = now.tm_hour * 60 + now.tm_min
        for row in self.today_classes():
            m = re.match(r"(\d{2}):(\d{2})-(\d{2}):(\d{2})", row)
            if not m:
                continue
            s = int(m.group(1)) * 60 + int(m.group(2))
            e = int(m.group(3)) * 60 + int(m.group(4))
            if s <= cur <= e:
                return row + "（这会儿正在上）"
            if 0 < s - cur <= before:
                return row + f"（还有 {s - cur} 分钟开始）"
            if 0 <= cur - e <= after:
                return row + "（刚下课不久）"
        return ""
