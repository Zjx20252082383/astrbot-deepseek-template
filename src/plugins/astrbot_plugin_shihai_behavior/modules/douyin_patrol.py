# -*- coding: utf-8 -*-
"""抖音评论自动巡逻：自己看评论、自己写回复、自己发出去。

鑫鑫的要求（2026-11-15）：「让她自己回，不用我管，她发作品向我要验证码就行」。
所以这条链路上**没有人工确认**——但它必须有工程护栏，因为「发出去」不可撤销：

  1. 只读扫描：`web_douyin.py scan` 只读页面，不动任何按钮。
  2. 台账去重：`data/douyin_media/replied_comments.json` 里回过的 key 不再回。
  3. 频率上限：每轮 ≤3 条、每小时 ≤6 条、每天 ≤20 条。
  4. 内容护栏：广告/引流/链接/超长评论一律跳过；回复超过 40 字截断。
  5. 连续失败 3 次 → 停 1 小时，避免把风控打醒。
  6. 发布（publish）**不在这条链路里**：发作品仍然要鑫鑫的验证码/口令。

为什么要它：旧链路只会在对话里被调用，且作品 ID 写死一条，
新作品的评论既读不到、也没人去看。
"""
from __future__ import annotations
try:
    from .._paths import REPO
except ImportError:  # 直接以 modules 为顶层包运行（CLI/自测）
    from _paths import REPO

import asyncio
import json
import re
import subprocess
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Optional

from astrbot.api import logger

from .provider_pick import pick_provider, log_len

PROJ = REPO
WEB_SCRIPT = PROJ / "ops" / "douyin_post" / "web_douyin.py"
STATE_FILE = PROJ / "data" / "douyin_media" / ".patrol_state.json"
# 12:00 汇报要合并的两份账本：自己作品下的回复 / 刷抖音时在别人视频下留的话。
REPLY_FILE = PROJ / "data" / "douyin_media" / "replied_comments.json"
WATCH_FILE = PROJ / "data" / "plugin_data" / "shihai" / "douyin_watch.json"
# App 那边的聊天记录，跟 serve.py 的 CHAT_FILE 是同一个文件（两边都发）。
APP_CHAT_FILE = REPO / "src" / "front_end" / "chat_history.json"
REPORT_WINDOW = 86400        # 往前看 24 小时
REPORT_APP_MAX = 8           # 塞进 App 聊天页时最多保留几条明细，别把页面刷满
# 这条不是她说的话而是「平台已有作者回复，跳过」之类的占位，不算发言。
_REPORT_SKIP = re.compile(r"^\s*[（(]")

SYSTEM_PROMPT = (
    "你是小满，一只住在识海里的鲸鱼娘，说话软、短、带一点自嘲的俏皮，"
    "偶尔冒出很小的哲思。现在你在回抖音评论。"
    "规则：只写一句回复，不超过 25 个字；不要引号、不要解释、不要 @、不要链接、"
    "不要提自己是 AI；不用「亲」「宝子」这类电商腔；不承诺任何事、不留联系方式；"
    "不要提「识海」「记忆」「token」「插件」「模型」这类只有鑫鑫听得懂的内部词——"
    "评论区是陌生人，听不懂就会显得奇怪；"
    "不要复述对方的昵称（读起来像自动回复，也容易拼错表情符号）；"
    "对方只发一个表情包时，轻轻接一句就行，不用猜它什么意思；"
    "对方骂人就软软地绕开，不还嘴。只输出这一句话本身。"
)

# 明显是广告/引流/风险内容：不接，避免替人转发
_SKIP_PATTERNS = (
    r"http", r"www\.", r"微信", r"加我", r"私信", r"vx", r"VX", r"群", r"代发",
    r"刷", r"兼职", r"返利", r"二维码", r"扫码", r"合作", r"商务",
)


class DouyinPatrol:
    """后台巡逻循环。单个实例，随插件 initialize / terminate 起停。"""

    # 2026-11-16 鑫鑫定：从「15 分钟一轮」改成「每天 12:00 执行一次」。
    # 原来 900s 一轮全天扫一遍页面，一天 96 次 Playwright 启动；绝大多数轮次
    # 只打印「没有待回评论」，白开浏览器。该做的事只有一件：中午看一眼新评论。
    #
    # 2026-11-20 鑫鑫定：12:00 回评论这件事整体交给观测台那条 cron
    # （job ecb607ce「每天中午自己回评论」，active_agent 驱动），
    # 这里**不再回评论**，只负责「先评论、后汇报」里的后半截。
    #
    # 2026-11-25 鑫鑫定：中午那条汇报太吵（昨晚 22:31 的一句，第二天 12:10 又冒一遍），
    # 改到夜里 23:20 报一次，赶在 23:30「每晚写日记」之前，跟日记连着看；
    # 账本改游标制：只报上次汇报之后的新发言，每条只报一次。
    RUN_HOUR = 23
    RUN_MINUTE = 20
    REPLY_ENABLED = False   # 回评论已交给 cron；这里的 one_round() 只留作回滚用
    WARMUP = 90             # 启动后先等 90 秒，别和插件初始化抢资源
    MAX_PER_ROUND = 3
    MAX_PER_HOUR = 6
    MAX_PER_DAY = 20
    SCAN_TIMEOUT = 300      # 一次扫描最多 5 分钟（要开 3 个评论页）
    REPLY_TIMEOUT = 300
    REPLY_MAX_CHARS = 40

    def __init__(self, context, enabled: bool = True, sender=None,
                 bg_provider_id: str = ""):
        self.context = context
        # 后台链路专用 provider（2026-11-20）：回评论属于"事后补"，用不思考的
        # 副本省钱；空值=走会话模型。由 main.py 从 toolbox.bg_provider_id 传入。
        self.bg_provider_id = str(bg_provider_id or "")
        self.sender = sender          # 汇报要私聊发给鑫鑫；为空则只写 App
        self.enabled = enabled
        self._task: Optional[asyncio.Task] = None
        self._fails = 0
        self._paused_until = 0.0

    # ---------- 状态 ----------

    def _load_state(self) -> dict:
        try:
            return json.loads(STATE_FILE.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001 - 首次运行没有状态文件
            return {"sent": []}

    def _save_state(self, st: dict) -> None:
        try:
            STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
            STATE_FILE.write_text(json.dumps(st, ensure_ascii=False), encoding="utf-8")
        except Exception as e:  # noqa: BLE001
            logger.warning(f"[douyin-patrol] 状态写入失败: {type(e).__name__} {e}")

    def _quota_left(self, st: dict) -> int:
        now = time.time()
        sent = [t for t in (st.get("sent") or []) if isinstance(t, (int, float))]
        last_hour = [t for t in sent if now - t < 3600]
        last_day = [t for t in sent if now - t < 86400]
        left = min(self.MAX_PER_ROUND,
                   self.MAX_PER_HOUR - len(last_hour),
                   self.MAX_PER_DAY - len(last_day))
        return max(0, left)

    # ---------- 生命周期 ----------

    def start(self) -> None:
        if not self.enabled or self._task is not None:
            return
        self._task = asyncio.create_task(self._loop())
        logger.info("[douyin-patrol] 评论自动巡逻已启动（每天 %02d:%02d 一次，每次≤%d 条）",
                    self.RUN_HOUR, self.RUN_MINUTE, self.MAX_PER_ROUND)

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None

    def _delay_to_next_run(self) -> float:
        """到下一个 12:00 还有多少秒；今天已过就排到明天。"""
        now = datetime.now()
        target = now.replace(hour=self.RUN_HOUR, minute=self.RUN_MINUTE,
                             second=0, microsecond=0)
        if target <= now:
            target += timedelta(days=1)
        return max(60.0, (target - now).total_seconds())

    async def _loop(self) -> None:
        await asyncio.sleep(self.WARMUP)
        while True:
            # 先等到 12:10 再动手。原来这里是「睡 90 秒 → 立刻 one_round() → 再排到明天」，
            # 于是每次重启都会当场多回一轮：11-20 00:29 启动，00:32 就回了一条，
            # 看上去像「时不时就回一次」，其实是重启在回，不是定时在回。
            delay = self._delay_to_next_run()
            logger.info("[douyin-patrol] 下一轮 %d 分钟后（每天 %02d:%02d 汇报一次）",
                        delay // 60, self.RUN_HOUR, self.RUN_MINUTE)
            await asyncio.sleep(delay)
            # 12:00 由 cron 先回评论，这里 12:10 只做汇报：
            # 把她昨天在评论区说过的话汇总成一条，QQ 和 App 各发一份。
            try:
                await self.report_round()
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001 - 循环不能因单次异常退出
                logger.warning(f"[douyin-patrol] 汇报异常: {type(e).__name__} {e}")
            # 回评论默认关掉了（REPLY_ENABLED=False）；保留这段是为了随时能切回来。
            if self.REPLY_ENABLED:
                try:
                    await self.one_round()
                except asyncio.CancelledError:
                    raise
                except Exception as e:  # noqa: BLE001
                    logger.warning(f"[douyin-patrol] 本轮异常: {type(e).__name__} {e}")

    # ---------- 每日汇报 ----------

    def _collect_statements(self, since: Optional[float] = None) -> list[dict]:
        """上次汇报之后她在评论区说过的话，把两份账本合成一条时间线。"""
        now = time.time()
        floor = float(since) if since else (now - REPORT_WINDOW)
        rows: list[dict] = []
        # 1) 自己作品下的回复（replied_comments.json）
        try:
            data = json.loads(REPLY_FILE.read_text(encoding="utf-8"))
            for it in (data if isinstance(data, list) else []):
                if not isinstance(it, dict):
                    continue
                ts = float(it.get("ts") or 0)
                if not ts or ts < floor:
                    continue
                reply = str(it.get("reply") or "").strip()
                # 「(平台已有作者回复，跳过)」这类占位不是她说的话
                if not reply or _REPORT_SKIP.match(reply):
                    continue
                rows.append({"ts": ts, "where": "own",
                             "to": str(it.get("name") or ""),
                             "said": reply,
                             "them": str(it.get("orig") or "").strip()})
        except Exception as e:  # noqa: BLE001 - 账本缺失就当这条来源为空
            logger.warning(f"[douyin-patrol] 读回复账本失败: {type(e).__name__} {e}")
        # 2) 刷抖音时在别人视频下留的话（douyin_watch.json 的 acts）
        try:
            st = json.loads(WATCH_FILE.read_text(encoding="utf-8"))
            for a in ((st.get("acts") or []) if isinstance(st, dict) else []):
                if not isinstance(a, dict):
                    continue
                if a.get("kind") != "comment" or not a.get("sent"):
                    continue
                ts = float(a.get("at") or 0)
                if not ts or ts < floor:
                    continue
                said = str(a.get("text") or "").strip()
                if not said:
                    continue
                rows.append({"ts": ts, "where": "other", "to": "",
                             "said": said, "them": str(a.get("video_id") or "")})
        except Exception as e:  # noqa: BLE001
            logger.warning(f"[douyin-patrol] 读刷抖音账本失败: {type(e).__name__} {e}")
        rows.sort(key=lambda r: r["ts"])
        return rows

    def _format_report(self, rows: list[dict]) -> str:
        # 2026-12-11：原来开头是「这段在评论区说了 N 句：」，读着像工作日志。
        # 去掉计数，让话本身先出来。
        lines = ["这是我这段时间在评论区留下的几句："]
        for r in rows[:REPORT_APP_MAX]:
            t = datetime.fromtimestamp(r["ts"]).strftime("%H:%M")
            if r["where"] == "own":
                who = r["to"] or "有人"
                lines.append(f"· {t} 回 @{who}：{r['said']}")
            else:
                lines.append(f"· {t} 在别人视频下留言：{r['said']}")
        if len(rows) > REPORT_APP_MAX:
            lines.append(f"…另外还有 {len(rows) - REPORT_APP_MAX} 句")
        return "\n".join(lines)

    def _write_app_chat(self, text: str) -> None:
        """写进 App 聊天记录：与 serve.py 的 CHAT_FILE 同一个文件、同一套结构。"""
        today = datetime.now().strftime("%Y-%m-%d")
        try:
            data = json.loads(APP_CHAT_FILE.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                data = {}
        except Exception:  # noqa: BLE001 - 首次没有文件
            data = {}
        if not isinstance(data.get("items"), list):
            data = {"date": today, "items": []}
        # 跟 serve.py 对齐：跨天不清空，只把 date 推到今天，历史接着往下排。
        data["date"] = today
        items = data.get("items")
        if not isinstance(items, list):
            items = []
        items.append({"role": "assistant", "text": text, "ts": int(time.time())})
        data["items"] = items[-400:]
        try:
            APP_CHAT_FILE.parent.mkdir(parents=True, exist_ok=True)
            tmp = APP_CHAT_FILE.with_name(APP_CHAT_FILE.name + ".tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            tmp.replace(APP_CHAT_FILE)
        except Exception as e:  # noqa: BLE001 - 写不进去不影响 QQ 那份
            logger.warning(f"[douyin-patrol] 写 App 聊天记录失败: {type(e).__name__} {e}")

    async def report_round(self) -> None:
        """把上次汇报之后的新发言汇总成一条，QQ 和 App 各发一份。"""
        st = self._load_state()
        try:
            since = float(st.get("last_report_at") or 0)
        except (TypeError, ValueError):
            since = 0.0
        rows = self._collect_statements(since or None)
        if not rows:
            logger.info("[douyin-patrol] 上次汇报之后没有新发言，不汇报也不打扰")
            return
        text = self._format_report(rows)
        logger.info("[douyin-patrol] 汇报 %d 句（own=%d other=%d）", len(rows),
                    sum(1 for r in rows if r["where"] == "own"),
                    sum(1 for r in rows if r["where"] == "other"))
        self._write_app_chat(text)
        # 游标推进：App 那份已落盘，就算 QQ 没送到也不算丢，
        # 否则同一句会一直挂在账本上，第二天再报一遍。
        st["last_report_at"] = time.time()
        self._save_state(st)
        if self.sender is not None:
            try:
                ok = await self.sender.send(text, single=True)
                if not ok:
                    logger.warning("[douyin-patrol] 汇报 QQ 发送未确认")
            except Exception as e:  # noqa: BLE001 - 发不出去已经写进 App 了
                logger.warning(f"[douyin-patrol] 汇报 QQ 发送异常: {type(e).__name__} {e}")

    # ---------- 单轮 ----------

    async def _run_script(self, args: list[str], timeout: int) -> tuple[int, str]:
        cmd = [sys.executable, str(WEB_SCRIPT), *args]
        proc = await asyncio.to_thread(
            subprocess.run, cmd, capture_output=True, text=True,
            encoding="utf-8", timeout=timeout, cwd=str(PROJ))
        return proc.returncode, (proc.stdout or "") + (proc.stderr or "")

    async def one_round(self) -> None:
        if time.time() < self._paused_until:
            return
        st = self._load_state()
        left = self._quota_left(st)
        if left <= 0:
            logger.info("[douyin-patrol] 配额用完，本轮跳过")
            return

        rc, out = await self._run_script(["scan", "--works", "3"], self.SCAN_TIMEOUT)
        line = ""
        for ln in out.splitlines():
            if ln.startswith("SCAN_JSON:"):
                line = ln[len("SCAN_JSON:"):]
        if not line:
            logger.warning(f"[douyin-patrol] 没读到扫描结果 rc={rc} 尾部={out.strip()[-160:]}")
            self._fails += 1
            self._maybe_pause()
            return

        try:
            items = json.loads(line)
        except Exception as e:  # noqa: BLE001
            logger.warning(f"[douyin-patrol] 扫描 JSON 解析失败: {e}")
            return

        if not items:
            logger.info("[douyin-patrol] 没有待回评论")
            self._fails = 0
            return

        logger.info("[douyin-patrol] 待回 %d 条，本轮最多 %d 条", len(items), left)
        ok = 0
        for it in items[:left]:
            text = await self._compose(it)
            if not text:
                continue
            if not self._safe(text):
                logger.info("[douyin-patrol] 回复内容过闸失败，跳过 %s", it.get("name"))
                continue
            rc, out2 = await self._run_script(
                ["reply", "--work-id", str(it["work_id"]),
                 "--match", str(it["name"]), "--text", text, "--confirm"],
                self.REPLY_TIMEOUT)
            if rc == 0 and "REPLY_OK" in out2:
                ok += 1
                st.setdefault("sent", []).append(time.time())
                self._save_state(st)
                logger.info("[douyin-patrol] 已回 %s（作品 %s）→ %s",
                            it.get("name"), it.get("work_id"), text)
            else:
                self._fails += 1
                logger.warning("[douyin-patrol] 回复失败 %s rc=%s 尾部=%s",
                               it.get("name"), rc, out2.strip()[-140:])
                self._maybe_pause()
                break

        if ok:
            self._fails = 0

    def _maybe_pause(self) -> None:
        if self._fails >= 3:
            self._paused_until = time.time() + 3600
            self._fails = 0
            logger.warning("[douyin-patrol] 连续失败，暂停 1 小时")

    # ---------- 生成回复 ----------

    async def _compose(self, item: dict) -> str:
        raw = str(item.get("raw") or "")
        orig = str(item.get("orig") or "")
        if any(re.search(p, raw) for p in _SKIP_PATTERNS):
            logger.info("[douyin-patrol] 疑似广告/引流，跳过 %s", item.get("name"))
            return ""
        prompt = f"有人在你的作品下留言。\n留言人：{item.get('name','')}\n留言内容：{orig}\n请回一句。"
        try:
            provider = pick_provider(self.context, self.bg_provider_id, "douyin-patrol")
            if provider is None:
                logger.warning("[douyin-patrol] 没有可用 provider，跳过")
                return ""
            resp = await provider.text_chat(prompt=prompt, system_prompt=SYSTEM_PROMPT)
            text = ""
            for attr in ("completion_text", "result_chain"):
                v = getattr(resp, attr, None)
                if v:
                    text = v.get_plain_text() if hasattr(v, "get_plain_text") else str(v)
                    if text.strip():
                        break
            text = (text or "").strip().strip('"“”').strip()
            text = text.replace("\n", " ").strip()
            # 埋点记**截断前**的长度：下面按 REPLY_MAX_CHARS 截到 40，
            # 记截断后永远是常数，看不出模型有没有变懒（2026-11-20）。
            log_len("douyin-patrol", text)
            return text[: self.REPLY_MAX_CHARS]
        except Exception as e:  # noqa: BLE001
            logger.warning(f"[douyin-patrol] 生成失败: {type(e).__name__} {e}")
            return ""

    @staticmethod
    def _safe(text: str) -> bool:
        if not text or len(text) > 60:
            return False
        if any(re.search(p, text) for p in _SKIP_PATTERNS):
            return False
        return True
