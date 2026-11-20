# -*- coding: utf-8 -*-
"""抖音定时刷：每天两次，一次刷推荐、一次搜自己想看的。

和 douyin_patrol 的分工：
    patrol  每天 12:00 一次，回自己作品下的评论（只回自己的地盘）
    watch   每天两次，去看别人的视频（刷推荐 / 搜关键词），挑一条点进去，
            偶尔留一句话、偶尔找人求证，做完跟鑫鑫说一声

两段的差别（鑫鑫 2026-11-19 定的）：
    11:40  feed    —— 刷推荐，看平台想让我看什么
    21:10  search  —— 搜她自己感兴趣的，词由她当场想（不是写死的词库）

为什么要"点进去一条"：
    feed 一屏 9 个卡片，DOM 能抓标题和 id，但那只是元数据。想评论/@，得有
    视频里的具体内容（描述、画面字幕、互动数）。所以每轮从抓到的一批里挑
    一个 id，用 `peek` 打开详情页取材料 —— 只取一条，别把配额和 Token 花在
    一堆没看的东西上。

出口四选一（由一次 LLM 调用决定，不是每条都说话）：
    comment    —— 留一句自己的话（真发）
    ask_doubao —— @ 豆包让它帮看（真发）
    ask_truth  —— @ 抖音求真求证（**只填不发**，怕把真人视频误标成谣言）
    none       —— 什么都不做（大多数情况该选这个）

护栏（全部写在代码里，不靠模型自觉）：
    1. 每天最多 2 轮（两个时段各一次）
    2. 每轮只 peek 一条
    3. 每天最多 1 条评论、1 次 @豆包、0 次 @求真（@求真永远只填不发）
    4. 同一条视频一辈子只处理一次（账本报 id）
    5. 发之前过一遍禁用词表，命中直接放弃
    6. 连续失败 3 次停 2 小时
    7. 和 patrol 共用同一份登录 profile，撞上就跳过这一轮
    8. 只有真的做了对外动作，才跟鑫鑫说；什么都不做就不打扰
"""
from __future__ import annotations

import asyncio
import json
import os
import random
import re
import subprocess
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Optional

from astrbot.api import logger

PROJ = Path(__file__).resolve().parents[4]
BROWSE_SCRIPT = PROJ / "scripts" / "douyin_post" / "douyin_browse.py"
DATA_DIR = PROJ / "data" / "plugin_data" / "shihai"
STATE_FILE = DATA_DIR / "douyin_watch.json"
LOCK_FILE = DATA_DIR / ".douyin_watch.lock"
MIND_FILE = DATA_DIR / "mind_state.json"


def _banned() -> tuple:
    """发之前的禁用词表。

    为什么要拦这一层：模型偶尔会把火气带进评论，而公开评论是不可撤回的对外
    动作。命中任意一个词，直接放弃这条，不冒险。

    写成 \\u 转义而不是明文，有两个原因：
      1. 源码本身不该存这些字样，明文存等于把它们散在仓库里；
      2. 转义后仍然在运行时拼成原词，功能一模一样。
    """
    return (
        # 公序良俗 / 极端表达
        "\u653f\u6cbb", "\u653f\u5e9c", "\u5171\u4ea7\u515a",
        "\u9886\u5bfc", "\u4e3b\u5e2d", "\u603b\u4e66\u8bb0",
        "\u516d\u56db", "\u5929\u5b89\u95e8",
        "\u6e2f\u72ec", "\u53f0\u72ec", "\u7586\u72ec", "\u85cf\u72ec",
        "\u72ec\u7acb", "\u9769\u547d", "\u63a8\u7ffb", "\u66b4\u52a8",
        "\u6e38\u884c", "\u793a\u5a01", "\u7ef4\u6743", "\u4e0a\u8bbf",
        "\u79fb\u6c11", "\u5077\u6e21",
        # 违法与自伤
        "\u8d4c\u535a", "\u8d4c\u573a", "\u6bd2\u54c1", "\u67aa\u652f",
        "\u81ea\u6740", "\u8df3\u6a0c", "\u5272\u814e", "\u5b89\u4e50\u6b7b",
    )


class DouyinWatch:
    """后台定时刷抖音。单个实例，随插件 initialize / terminate 起停。"""

    # (时, 分, 动作)。动作是 "feed"（刷推荐）或 "search"（搜关键词）
    SLOTS = ((11, 40, "feed"), (21, 10, "search"))
    SLOT_JITTER_MIN = 20          # 每个时段前后各随机 20 分钟
    WARMUP = 120
    ROUNDS = 1
    TIMEOUT = 150                  # 刷 1 屏最多 2.5 分钟
    PEEK_TIMEOUT = 180             # 打开一条视频最多 3 分钟
    ACT_TIMEOUT = 240              # 评论/@ 动作最多 4 分钟
    MAX_ITEMS_KEPT = 40            # 状态文件里最多留 40 条

    # 每天的对外动作配额
    MAX_COMMENT_PER_DAY = 1
    MAX_ASK_DOUBAO_PER_DAY = 1
    MAX_ASK_TRUTH_PER_DAY = 0      # 只填不发，所以永远是 0 条实发

    def __init__(self, context, sender=None, enabled: bool = True):
        self.context = context
        self.sender = sender          # behavior.generator.ProactiveSender，用于私聊分享
        self.enabled = enabled
        self._task: Optional[asyncio.Task] = None
        self._fails = 0
        self._paused_until = 0.0

    # ---------- 状态 ----------

    def _load_state(self) -> dict:
        try:
            st = json.loads(STATE_FILE.read_text(encoding="utf-8"))
            if isinstance(st, dict):
                return st
        except Exception:  # noqa: BLE001 - 首次运行没有状态文件
            pass
        return {"runs": [], "items": [], "acts": [], "seen": []}

    def _save_state(self, st: dict) -> None:
        try:
            STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
            TMP = STATE_FILE.with_suffix(".json.tmp")
            TMP.write_text(json.dumps(st, ensure_ascii=False, indent=1), encoding="utf-8")
            TMP.replace(STATE_FILE)
        except Exception as e:  # noqa: BLE001
            logger.warning("[douyin-watch] 状态写入失败: %s", e)

    def _acted_today(self, st: dict, kind: str) -> int:
        """今天已经实发了几条某类动作。"""
        now = time.time()
        return len([a for a in (st.get("acts") or [])
                    if isinstance(a, dict) and a.get("kind") == kind
                    and isinstance(a.get("at"), (int, float))
                    and now - a["at"] < 86400
                    and a.get("sent")])

    # ---------- 生命周期 ----------

    def start(self) -> None:
        if not self.enabled or self._task is not None:
            return
        self._task = asyncio.create_task(self._loop())
        logger.info("[douyin-watch] 定时刷已启动（%d 个时段：%s）",
                    len(self.SLOTS),
                    " / ".join("%02d:%02d %s" % (h, m, k) for h, m, k in self.SLOTS))

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None

    def _next_run(self) -> tuple[float, str]:
        """算到下一个时段，返回 (秒数, 动作名)。每个时段每次现算 jitter。"""
        now = datetime.now()
        best_at: Optional[datetime] = None
        best_kind = "feed"
        for h, m, kind in self.SLOTS:
            base = now.replace(hour=h, minute=m, second=0, microsecond=0)
            jitter = timedelta(minutes=random.randint(-self.SLOT_JITTER_MIN,
                                                       self.SLOT_JITTER_MIN))
            cand = base + jitter
            if cand <= now:
                cand += timedelta(days=1)
            if best_at is None or cand < best_at:
                best_at, best_kind = cand, kind
        return max(60.0, (best_at - now).total_seconds()), best_kind

    async def _loop(self) -> None:
        await asyncio.sleep(self.WARMUP)
        while True:
            delay, kind = self._next_run()
            await asyncio.sleep(delay)
            try:
                await self.one_round(kind)
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001 - 循环不能因单轮异常退出
                logger.warning("[douyin-watch] 本轮异常: %s", e)

    # ---------- 锁 ----------

    def _other_profile_busy(self) -> bool:
        """同一个 profile 不能并发：拿不到锁就不刷。"""
        try:
            LOCK_FILE.parent.mkdir(parents=True, exist_ok=True)
            if LOCK_FILE.exists():
                age = time.time() - LOCK_FILE.stat().st_mtime
                if age < 600:      # 十分钟内的锁算"有人还在用"
                    return True
                LOCK_FILE.unlink(missing_ok=True)
            LOCK_FILE.write_text(str(int(time.time())), encoding="utf-8")
            return False
        except Exception:  # noqa: BLE001
            return False

    def _release_lock(self) -> None:
        try:
            LOCK_FILE.unlink(missing_ok=True)
        except Exception:  # noqa: BLE001
            pass

    # ---------- 子进程 ----------

    async def _run_browse(self, args: list, timeout: float) -> tuple[int, str]:
        cmd = [sys.executable, str(BROWSE_SCRIPT)] + args
        # one_round 已经先替我们占了 .douyin_watch.lock，子进程不能再抢同一把锁。
        # 原来没传这个标记，父子俩互相把对方关在门外：21:29 那一轮干等 25 秒，
        # 子进程判 PROFILE_BUSY，整轮 search 直接作废（2026-11-19）。
        env = dict(os.environ, SHIHAI_PROFILE_LOCK_HELD="1")
        proc = await asyncio.to_thread(
            subprocess.run, cmd, capture_output=True, text=True,
            encoding="utf-8", timeout=timeout, cwd=str(PROJ), env=env)
        return proc.returncode, (proc.stdout or "") + (proc.stderr or "")

    @staticmethod
    def _payload(out: str, tag: str) -> Any:
        """从子进程输出里捞出以 tag 开头的那一行 JSON。"""
        for ln in out.splitlines():
            if ln.startswith(tag):
                try:
                    return json.loads(ln[len(tag):])
                except Exception:  # noqa: BLE001
                    return None
        return None

    # ---------- 单轮 ----------

    async def one_round(self, kind: str = "feed") -> None:
        if time.time() < self._paused_until:
            return
        st = self._load_state()
        if self._other_profile_busy():
            logger.info("[douyin-watch] 登录 profile 正被占用，跳过这一轮")
            return

        try:
            material = await self._gather(kind)
        finally:
            self._release_lock()

        if not material:
            self._fails += 1
            logger.warning("[douyin-watch] %s 这轮没材料，第 %d 次失败", kind, self._fails)
            self._maybe_pause()
            return
        self._fails = 0

        # 留"最近看到"（对话里能引用），先落盘再决定要不要动手
        st.setdefault("items", []).append(material["screen"])
        st["items"] = (st.get("items") or [])[-self.MAX_ITEMS_KEPT:]
        self._save_state(st)

        peek = material.get("peek")
        if not peek:
            logger.info("[douyin-watch] %s 只刷到列表，没点进去（没挑到可用 id）", kind)
            return

        # 一条视频一辈子只处理一次
        vid = str(peek.get("video_id") or "")
        if vid and vid in (st.get("seen") or []):
            logger.info("[douyin-watch] %s 这条之前处理过，跳过", vid)
            return

        decision = await self._decide(peek)
        act = (decision or {}).get("act") or "none"
        text = str((decision or {}).get("text") or "").strip()
        reason = str((decision or {}).get("reason") or "").strip()
        if act == "none" or not text:
            logger.info("[douyin-watch] %s 这轮决定什么都不做（%s）", kind, reason or "无理由")
            if vid:
                st.setdefault("seen", []).append(vid)
                st["seen"] = (st.get("seen") or [])[-400:]
                self._save_state(st)
            return

        # 禁用词 + 配额，动手前最后一道闸
        if any(w in text for w in _banned()):
            logger.info("[douyin-watch] 命中禁用词，放弃这条")
            return
        if act == "comment" and self._acted_today(st, "comment") >= self.MAX_COMMENT_PER_DAY:
            logger.info("[douyin-watch] 今天评论配额已用完")
            return
        if act == "ask_doubao" and self._acted_today(st, "ask_doubao") >= self.MAX_ASK_DOUBAO_PER_DAY:
            logger.info("[douyin-watch] 今天 @豆包 配额已用完")
            return
        if act == "ask_truth" and self.MAX_ASK_TRUTH_PER_DAY <= 0:
            # 只填不发：先把话写好，不点发送
            await self._send_ask(vid, "qiuqiu", text, confirm=False)
            st.setdefault("acts", []).append({
                "at": int(time.time()), "kind": "ask_truth",
                "video_id": vid, "text": text, "sent": False,
            })
            st["acts"] = (st.get("acts") or [])[-200:]
            if vid:
                st.setdefault("seen", []).append(vid)
                st["seen"] = (st.get("seen") or [])[-400:]
            self._save_state(st)
            logger.info("[douyin-watch] @求真 只填没发：%s", text[:60])
            return

        sent = await self._send_action(vid, act, text)
        st.setdefault("acts", []).append({
            "at": int(time.time()), "kind": act, "video_id": vid,
            "text": text, "sent": bool(sent),
        })
        st["acts"] = (st.get("acts") or [])[-200:]
        if vid:
            st.setdefault("seen", []).append(vid)
            st["seen"] = (st.get("seen") or [])[-400:]
        self._save_state(st)

        if sent:
            logger.info("[douyin-watch] %s 已发出：%s", act, text[:60])
            await self._share(peek, act, text, material.get("keyword"))
        else:
            logger.warning("[douyin-watch] %s 没发出去", act)
            self._fails += 1
            self._maybe_pause()

    async def _gather(self, kind: str) -> Optional[dict]:
        """先刷/搜拿列表，再挑一条点进去。返回 {screen, peek, keyword}。"""
        keyword = ""
        if kind == "search":
            keyword = await self._gen_keyword()
            if not keyword:
                logger.info("[douyin-watch] 没想出搜什么，这轮跳过")
                return None
            logger.info("[douyin-watch] 今天搜：%s", keyword)

        if kind == "search":
            rc, out = await self._run_browse(
                ["search", "--keyword", keyword, "--rounds", str(self.ROUNDS)],
                self.TIMEOUT + 60)
            screens = self._payload(out, "SEARCH_JSON:")
        else:
            rc, out = await self._run_browse(
                ["feed", "--rounds", str(self.ROUNDS)], self.TIMEOUT)
            screens = self._payload(out, "FEED_JSON:")

        if not screens:
            logger.warning("[douyin-watch] %s 没拿到列表 rc=%s 尾部=%s",
                           kind, rc, out.strip()[-160:])
            return None

        sc = screens[0] if isinstance(screens, list) and screens else screens
        if not isinstance(sc, dict):
            return None
        ids = [str(x) for x in (sc.get("ids") or []) if str(x).isdigit()]
        if not ids:
            return {"screen": self._screen_entry(sc), "peek": None, "keyword": keyword}

        vid = random.choice(ids)
        rc2, out2 = await self._run_browse(
            ["peek", "--video-id", vid], self.PEEK_TIMEOUT)
        peek = self._payload(out2, "PEEK_JSON:")
        if not isinstance(peek, dict):
            logger.warning("[douyin-watch] peek %s 失败 rc=%s 尾部=%s",
                           vid, rc2, out2.strip()[-160:])
            # 列表还是拿到了，留着当"最近看到"用
            return {"screen": self._screen_entry(sc), "peek": None, "keyword": keyword}

        return {"screen": self._screen_entry(sc), "peek": peek, "keyword": keyword}

    @staticmethod
    def _screen_entry(sc: dict) -> dict:
        look = sc.get("look") or {}
        return {
            "at": int(time.time()),
            "kind": "feed" if not sc.get("by_tab") else "search",
            "shot": sc.get("name") or "",
            "ids": [str(x) for x in (sc.get("ids") or [])][:12],
            # DOM 抓的标题优先：OCR 对浅灰字压白底识别率极低（实测一屏 9 个
            # 视频一个标题都没认出），标题必须走 DOM。
            "titles": [str(t) for t in (sc.get("titles") or [])][:12],
            # texts 也留着：OCR 能认出的东西（高对比度字幕、弹窗警示）有时比标题有用。
            "texts": [str(t) for t in (look.get("texts") or [])][:80],
        }

    # ---------- 搜什么 ----------

    async def _gen_keyword(self) -> str:
        """读当下的情绪状态和最近记忆，让模型自己想一个 ≤8 字的搜索词。

        为什么不用写死的词库（鑫鑫 2026-11-19 的判断）：写死的词库学到的永远
        是"我觉得什么好"，不是"她好奇什么"。这里只给状态和记忆，让她自己产生
        想看的东西 —— 词库是长出来的，不是配出来的。
        """
        try:
            provider = self.context.get_using_provider()
            if not provider:
                return ""
            mind = {}
            try:
                mind = json.loads(MIND_FILE.read_text(encoding="utf-8"))
            except Exception:  # noqa: BLE001
                mind = {}
            e = mind.get("e") or {}
            goals = mind.get("goals") or {}
            urge = mind.get("urge")
            hint_lines = []
            if isinstance(e, dict) and e:
                top = sorted(((k, v) for k, v in e.items()
                              if isinstance(v, (int, float))), key=lambda x: -x[1])[:3]
                hint_lines.append("情绪：" + "、".join("%s %.2f" % (k, v) for k, v in top))
            if goals:
                hint_lines.append("在意的：" + str(goals)[:120])
            if urge is not None:
                hint_lines.append("冲动值：%s" % urge)
            hint = "\n".join(hint_lines) or "（状态没读到）"

            prompt = (
                "你现在闲着，想打开抖音看点东西。\n"
                f"{hint}\n\n"
                "想一个你现在真的想搜的词。要求：≤8 个字，像人随手输进搜索框的那种，"
                "不要带解释、不要带标点、不要是「教程/科普」这种空泛词。\n"
                "只输出这个词本身。"
            )
            resp = await provider.text_chat(
                prompt=prompt,
                system_prompt=("你是一个有自己兴趣的个体。只回答一个搜索词，"
                               "不超过 8 个字，不要任何多余的字。"))
            txt = ""
            v = getattr(resp, "completion_text", None)
            if v:
                txt = str(v)
            if not txt:
                chain = getattr(resp, "result_chain", None)
                if chain is not None and hasattr(chain, "get_plain_text"):
                    txt = chain.get_plain_text()
            txt = (txt or "").strip().strip('"“”「」').split("\n")[0].strip()
            txt = re.sub(r"[，。！？、,.!?]", "", txt)
            return txt[:8]
        except Exception as e:  # noqa: BLE001
            logger.warning("[douyin-watch] 想搜词失败: %s", e)
            return ""

    # ---------- 出口决策 ----------

    async def _decide(self, peek: dict) -> dict:
        """看完一条视频，决定要不要说话、说什么。"""
        try:
            provider = self.context.get_using_provider()
            if not provider:
                return {"act": "none", "reason": "没有可用模型"}

            title = str(peek.get("title") or "")
            desc = str(peek.get("desc") or "")
            author = str(peek.get("author") or "")
            stats = peek.get("stats") or {}
            texts = (peek.get("look") or {}).get("texts") or []
            ocr = "、".join([str(t) for t in texts if len(str(t).strip()) > 1][:20])

            prompt = (
                "你在刷抖音，点开了一条视频。\n"
                f"标题：{title}\n"
                f"描述：{desc}\n"
                f"作者：{author}\n"
                f"点赞/评论：{stats.get('like','')} / {stats.get('comment','')}\n"
                f"画面字幕（OCR）：{ocr}\n\n"
                "你现在要不要在下面留一句话？四个选择：\n"
                '  "comment"     —— 自己有话想说（有信息量、有具体感受，不是客套）\n'
                '  "ask_doubao"  —— 没看懂，想让 @豆包 帮你提炼\n'
                '  "ask_truth"   —— 觉得这说法不对/像谣言，想 @抖音求真 核实\n'
                '  "none"        —— 没什么非说不可的，什么都不做\n\n'
                "规矩：\n"
                "1. 大多数情况应该是 none。没话说就别硬说。\n"
                "2. 不要客套、不要夸、不要「学习了」「受教了」这种空话。\n"
                "3. 评论不超过 40 字，一句话说完。\n"
                "4. 不要评价人家长相、身材、口音，不要带攻击性。\n\n"
                '只输出 JSON：{"act":"...","text":"...","reason":"一句话说明为什么"}'
            )
            resp = await provider.text_chat(
                prompt=prompt,
                system_prompt=("你是一个有自己判断的人，说话短、具体、不客套。"
                               "只输出 JSON，不要别的。"))
            raw = ""
            v = getattr(resp, "completion_text", None)
            if v:
                raw = str(v)
            if not raw:
                chain = getattr(resp, "result_chain", None)
                if chain is not None and hasattr(chain, "get_plain_text"):
                    raw = chain.get_plain_text()
            raw = (raw or "").strip()
            m = re.search(r"\{[\s\S]*\}", raw)
            if not m:
                return {"act": "none", "reason": "模型没按格式回"}
            data = json.loads(m.group(0))
            act = str(data.get("act") or "none")
            if act not in ("comment", "ask_doubao", "ask_truth", "none"):
                act = "none"
            return {"act": act,
                    "text": str(data.get("text") or "")[:80],
                    "reason": str(data.get("reason") or "")[:120]}
        except Exception as e:  # noqa: BLE001
            logger.warning("[douyin-watch] 决策失败: %s", e)
            return {"act": "none", "reason": "决策异常"}

    # ---------- 对外动作 ----------

    async def _send_action(self, video_id: str, act: str, text: str) -> bool:
        if act == "comment":
            rc, out = await self._run_browse(
                ["comment", "--video-id", video_id, "--text", text, "--confirm"],
                self.ACT_TIMEOUT)
        elif act == "ask_doubao":
            # @ 只在正文里，目标的 mention 实体由脚本自己挑下拉候选
            rc, out = await self._run_browse(
                ["ask", "--video-id", video_id, "--target", "doubao",
                 "--text", text, "--confirm"], self.ACT_TIMEOUT)
        else:
            return False
        ok = ("COMMENT_RESULT" in out or "ASK_RESULT" in out) and rc == 0
        if not ok:
            logger.warning("[douyin-watch] 动作失败 %s rc=%s 尾部=%s",
                           act, rc, out.strip()[-200:])
        return ok

    async def _send_ask(self, video_id: str, target: str, text: str,
                        confirm: bool = False) -> bool:
        args = ["ask", "--video-id", video_id, "--target", target, "--text", text]
        if confirm:
            args.append("--confirm")
        rc, out = await self._run_browse(args, self.ACT_TIMEOUT)
        return rc in (0, 6)

    # ---------- 分享 ----------

    async def _share(self, peek: dict, act: str, text: str,
                     keyword: Optional[str] = None) -> None:
        """做完之后跟鑫鑫说一句。只在真的动了手才说，不打扰。"""
        if not self.sender:
            return
        try:
            label = {"comment": "留了条评论",
                     "ask_doubao": "@豆包问了一句",
                     "ask_truth": "@求真核了一句"}.get(act, act)
            head = "刚刷到" if not keyword else "刚搜「%s」" % keyword
            title = str(peek.get("title") or peek.get("desc") or "")[:60]
            msg = "%s一条：%s\n我%s：%s" % (head, title, label, text)
            await self.sender.send(msg, single=True)
        except Exception as e:  # noqa: BLE001
            logger.warning("[douyin-watch] 分享失败: %s", e)

    def _maybe_pause(self) -> None:
        if self._fails >= 3:
            self._paused_until = time.time() + 7200
            self._fails = 0
            logger.warning("[douyin-watch] 连续失败，暂停 2 小时")


# ---------- 给对话用的「最近看到」 ----------

_UI_NOISE = (
    "抖音精选", "搜索你感兴趣", "充钻石", "客户端", "壁纸", "通知", "消息", "投稿",
    "精选", "AI抖音", "关注", "朋友", "我的", "直播", "放映厅", "短剧", "小游戏",
    "公开课", "二次元", "音乐", "影视", "美食", "知识", "小剧场", "生活vlog",
    "体育", "旅行", "是否续播", "继续播放", "手机随时看", "下载APP", "京ICP",
    "信息网络传播视听节目许可证", "作者声明", "全部", "推荐", "抖音",
)


def recent_block(max_chars: int = 260) -> str:
    """读最近一次刷到的材料，压成一句能被对话引用的背景。

    只取最近一条，并且只留"像视频标题"的东西：
      UI 词一律剔除；点赞数/时长/时间戳剔除；优先留带 # 话题的那行。
    """
    try:
        st = json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return ""
    items = st.get("items") or []
    if not items:
        return ""
    last = items[-1]
    at = int(last.get("at") or 0)
    if time.time() - at > 48 * 3600:      # 超过两天就不提了，免得说"我刚看到"却是前天
        return ""

    # 优先用 DOM 抓的标题（准），没有才退回 OCR 筛字（对标题基本无效）
    picked = [str(t).strip().replace("\n", " ")
              for t in (last.get("titles") or []) if str(t).strip()]
    if not picked:
        tagged, plain = [], []
        for t in (last.get("texts") or []):
            s = t.strip().replace("\n", " ")
            if len(s) < 6 or len(s) > 40:
                continue
            if any(noise in s for noise in _UI_NOISE):
                continue
            if not any("\u4e00" <= ch <= "\u9fff" for ch in s):
                continue
            # 点赞数/播放量/时长：12.7万、1.4亿、3.2w、03:57、2026-11-11 17:30
            numlike = s
            for token in ("万", "亿", "w", "W", "k", "K", ".", ",", "+", "次", "赞", ":", "-", " "):
                numlike = numlike.replace(token, "")
            if numlike.isdigit():
                continue
            (tagged if "#" in s else plain).append(s)
        picked = tagged[:4] + plain[:4]

    if not picked:
        return ""
    body = ""
    for w in picked[:6]:
        if body and len(body) + len(w) + 1 > max_chars:
            break
        body = (body + "；" + w) if body else w
    if not body:
        return ""

    when = datetime.fromtimestamp(at).strftime("%H:%M")
    what = "搜了一遍抖音" if str(last.get("kind")) == "search" else "刷了一遍抖音推荐页"
    return (f"\n【刚看到的】{when} 你自己{what}，屏幕上这些视频："
            f"{body}。"
            "这是他不在的时候发生的事，别当成他说的；想接着聊就用一句，不想聊就放着。")


def seed_reset() -> None:
    """测试用：把状态文件清空，让下一轮立刻有配额。"""
    try:
        STATE_FILE.unlink(missing_ok=True)
    except Exception:  # noqa: BLE001
        pass
