"""识海行为与适配总成（astrbot_plugin_shihai_behavior）——论文 §5.9/§12/§13.1。

分层契约（数据目录 data/plugin_data/shihai/，契约目录名不随插件改名变化）：
  读  mind_state.json   ← 核心 astrbot_plugin_shihai（z(t) 快照 + fire_pending）
  写  shihai_fired.json → 核心（主动消息发送回执，核心下一 tick 消费）

本插件 = 识海行为与适配的统一出口：
  · 行为模块：涌现行为空间（behaviors.json）+ 策略π + 意图包出口 + 主动执行
  · 工具箱套件：告状/传话/余额/语音听说唱/QQ动作/短记忆/控制台（suite.py）
  · RVC 翻唱（cover.py，love/happy 阈值驱动）
  · 平台适配核心：戳一戳/查资料/mface 补丁/心境工具（dafeiyu_core.py）
  · 画图（draw.py，通义万相）

涌现接口：behaviors.json 每个行为声明触发条件（情绪/目标阈值、锚点类型），
行为由动力学状态自然涌现；增删行为改文件或调 behavior_tune，无需改代码。
调参接口：WebUI 配置（β/固定指令/生成参数 + 五套件组 + 翻唱/画图组）
+ behavior_list / behavior_tune / behavior_fire_now / cover_tune 工具。
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import random
import re
import socket
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, Optional
from urllib.parse import urlparse

from astrbot.api import AstrBotConfig, logger
from astrbot.api.event import AstrMessageEvent, MessageChain, filter
from astrbot.api.provider import ProviderRequest
from astrbot.api.star import Context, Star, register
from astrbot.api.message_components import Plain
from astrbot.core.utils.astrbot_path import get_astrbot_plugin_data_path

from . import persona_loader as persona_mod
from .behavior import actions as act_mod
from .behavior import intent as intent_mod
from .behavior.evolution import EvolutionEngine
from .behavior.generator import ProactiveSender, split_bubbles
from .behavior.policy import PolicyEngine
from .behavior.tasks import TaskEngine
from .behavior.schedule import ScheduleStore
from .cover import CoverMixin
from .dafeiyu_core import DafeiyuCoreMixin
from .draw import DrawMixin
from .modules import privacy_gate as privacy_mod
from .modules import social_context as social_mod
from .modules import utterance_mode as utterance_mod
from .modules import douyin_patrol as patrol_mod
from .modules import douyin_watch as watch_mod
from .modules import asr as asr_mod
from .modules import context_builder as ctx_builder
from .modules.toolbox import _SelfBotEvent
from .suite import ToolboxSuiteBase

# 唱歌出口失败后的熔断时长：这一小时内不再把 ai_cover 当成可用出口
# （音源因版权/VIP 拿不到属于持续性故障，重试一次就够，不该每 20s 撞一次）
COVER_FAIL_COOLDOWN = 3600

PLUGIN_NAME = "astrbot_plugin_shihai_behavior"
STATE_DIR_NAME = "shihai"  # 契约：与核心共享的数据目录

# 指代消解用的对象词表：命中即记为"当前焦点"，后续「她/他/它」绑定到它。
# 只收关系称谓，不收泛词，避免把「朋友」这类高频词误当焦点。
_FOCUS_WORDS = (
    "姐姐", "妹妹", "哥哥", "弟弟", "妈妈", "爸爸", "母亲", "父亲",
    "奶奶", "爷爷", "姥姥", "姥爷", "闺女", "儿子",
    "室友", "同桌", "同学", "老师", "导员", "辅导员",
    "女朋友", "男朋友", "对象", "前任", "舍友", "同事", "老板", "学长", "学姐",
)
_FOCUS_PRONOUNS = ("她", "他", "它")
_FOCUS_TTL = 6 * 3600  # 6 小时内的指代还算"最近说的那个人"



def _as_bool(v: Any, default: bool) -> bool:
    if isinstance(v, bool):
        return v
    return str(v).strip().lower() in ("1", "true", "yes", "on")


# 舞台指示：她给自己写的表演标注（【语气：沉了一下，认真接】这类）。
# 只该喂给 TTS，绝不能出现在聊天文本里，更不能进历史。
_TONE_TAG_RE = re.compile(r"【语气[：:][^】]*】")
_STAGE_LINE_RE = re.compile(r"(?m)^\s*【[^】\n]{0,16}】\s*$")
# 替对方写台词：「用户：对，这个真。」这种做法她在演两人对话（剧本写法），
# 观众会以为你真的说过这句。2026-11-15 实测历史里有 2 条 assistant 存了这个样本，
# 她下一轮读到就继续照着写，形成自我强化 —— 所以在出口就整行删掉。
_USER_DIALOGUE_RE = re.compile(r"(?m)^\s*用户[：:][^\n]*$")

# 当轮注入（时间戳 + 旧事 + 记忆 + 片段）拼在 user 消息末尾，框架会把它一起存进历史。
# 下一轮再读一遍就是纯浪费——它只对生成它的那一轮有用。裁剪历史时按这个标记截断。
_TIME_INJECT_RE = re.compile(r"\n[（(]现在是[^\n]*[）)][\s\S]*$")

# AstrBot 每轮往消息尾部注 <system_reminder>Current datetime: …</system_reminder>。
# 这是纯机器时间戳，对模型没有任何信息价值，但框架会把它随消息一起写进历史，
# 于是每轮都要为前面几十条旧时间戳重新付费。实测 50 条历史里累积到 700~800 字符。
# 只在这种「剥完还剩内容」的情况下才替换，避免整条消息被清空导致上游 400。
_SYSREMIND_RE = re.compile(r"<system_reminder>[\s\S]*?</system_reminder>")

# 图片附件落进历史时只是一行本地路径文本，真图是走 image_urls 交给模型看的，
# 这行路径对模型没有任何信息，纯占字符。换成占位符。
_IMG_PATH_RE = re.compile(r"^\s*\[Image Attachment:[^\]]*\]")

# 日记正文（写完后作为 tool 结果进历史）每轮都要重读全文，而且会随天数累积。
# 只留开头当索引，想知道全文让它调 read_diary —— 那才是按需付费。
_DIARY_KEEP = 120


def _shrink_machine_ctx(text: str) -> tuple[str, int]:
    """压掉历史里对模型没有信息价值的机器账，返回（新文本, 省下的字符数）。"""
    saved = 0
    t = text
    if _IMG_PATH_RE.match(t):
        saved += len(t) - 4
        t = "[图片]"
    elif t.lstrip().startswith("【20") and len(t) > _DIARY_KEEP:
        saved += len(t) - (_DIARY_KEEP + 1)
        t = t[:_DIARY_KEEP] + "…"
    return t, saved

# 气泡上限：分气泡是为了节奏，不是为了把一整段话拆成刷屏。
# 每多一个气泡，就多一条补发、多一条 assistant 历史，后续每一轮都要重读一遍。
MAX_BUBBLES = 6
BUBBLE_HARD_CHARS = 220

# 历史窗口：25 轮 = 50 句（user + assistant 各算一句）。用户 2026-11-15 口径。
CTX_MAX_MSGS = 50


def strip_stage_directives(text: str) -> str:
    """剥掉模型写进正文里的舞台指示（【语气：…】等）与替对方写的台词行。

    为什么要剥干净而不能只靠 auto_voice：标注一旦进 assistant 历史，她下一轮
    读到自己"说话都带格式"，就越写越多 —— 既出戏（观众看见导演讲戏），
    又白烧 token（每条历史都要在后续每轮重复计费）。
    """
    s = str(text or "")
    if not s:
        return s
    if "【" in s:
        s = _TONE_TAG_RE.sub("", s)
        s = _STAGE_LINE_RE.sub("", s)
    if "用户" in s:
        s = _USER_DIALOGUE_RE.sub("", s)
    s = re.sub(r"\n{3,}", "\n\n", s)
    return s.strip()


@register(
    PLUGIN_NAME,
    "识海项目组",
    "【识海·行为与适配】大肥鱼总成：涌现行为空间+策略π+意图包出口（Behavior API）"
    "⊕ 工具箱套件（告状/传话/余额/语音/QQ动作/短记忆/控制台）⊕ RVC翻唱 ⊕ 画图 ⊕ 戳一戳/查资料，含调参接口",
    "3.0.0",
)
class ShihaiBehaviorPlugin(CoverMixin, DafeiyuCoreMixin, DrawMixin, ToolboxSuiteBase):
    def __init__(self, context: Context, config: AstrBotConfig):
        # —— 套件基类：Star init + config + 五模块 setup + 配置迁移 + Web API —— #
        try:
            super().__init__(context, config)
        except TypeError:
            super().__init__(context, None)
        self._home_path = __name__  # handler 归位目标 = 本主模块
        self._rehome_handlers(__name__)

        # —— RVC 翻唱模块（数据目录常量不变，历史产物/缓存零迁移）—— #
        self.setup_cover(self.config)
        # —— 平台适配核心（mface 补丁 + 市场缓存）—— #
        self.setup_dafeiyu_core(context)
        # —— 画图模块（输出目录常量不变）—— #
        self.setup_draw()

        # —— 行为模块 —— #
        data_dir = Path(get_astrbot_plugin_data_path()) / STATE_DIR_NAME
        data_dir.mkdir(parents=True, exist_ok=True)
        self.state_path = str(data_dir / "mind_state.json")
        self.fired_path = str(data_dir / "shihai_fired.json")
        # 审计流：每轮一行（输入侧快照 + 最终文本）。不带这行，"她说的话符合当时状态吗"
        # 事后无法核 —— 意图包档位、注入的记忆条目、开口理由当轮就没了，只剩一句话。
        self.audit_path = str(data_dir / "shihai_audit.jsonl")
        self.registry_path = str(Path(__file__).parent / "behaviors.json")
        # 熟络度：记住"最熟到过什么程度"。瞬时 R 六小时就归零（衰减到 R_MIN=0.15），
        # 不能直接拿来说话的语气，否则她会隔一夜就对人冷淡。
        self._familiar = social_mod.Familiarity(data_dir / "familiarity.json")

        self.behaviors = act_mod.load_registry(self.registry_path)
        self.evolution = EvolutionEngine(
            data_dir,
            enabled=_as_bool(self.config.get("evolution_enabled", "true"), True),
            interval_hours=float(self.config.get("evolution_interval_hours", 24)))
        self.evolution.apply(self.behaviors)
        self.policy = PolicyEngine(
            beta=float(self.config.get("beta", 0.8)),
            explore_enabled=bool(self.config.get("explore_enabled", True)),
            epsilon_max=float(self.config.get("epsilon_max", 0.35)),
            epsilon_g0=float(self.config.get("epsilon_g0", 0.5)),
            epsilon_k=float(self.config.get("epsilon_k", 6.0)))
        self.evolution.apply_strategy(self.policy)
        self.watcher_interval = max(10, int(self.config.get("watcher_interval", 20)))
        self.gen_max_len = max(10, int(self.config.get("gen_max_len", 40)))
        self.owner_qid = str(self.config.get("owner_qid", ""))
        self.platform_id = str(self.config.get("platform_id", "qq"))
        self.bot_qid = str(self.config.get("bot_qid", ""))
        self.sender = ProactiveSender(context, self.owner_qid, self.platform_id)
        self.task_engine = TaskEngine(
            data_dir,
            send_text=self.sender.send,
            sms_records_path=Path(get_astrbot_plugin_data_path()) / "shihai_sms" / "sms_records.json")
        self._schedule = ScheduleStore(
            json_path=Path(__file__).parent / "schedule.json",
            fired_path=data_dir / "schedule_fired.json",
            watcher_interval=self.watcher_interval)

        # §12.5 提示词瘦身：指令只留"情绪一句、记忆引用一句、时间纪律一句、边界一句"。
        # 旧版 430 字/轮 → 新版约 160 字/轮；长解释交给意图包本身的时间标签与语料。
        self.intent_instruction_passive = str(self.config.get(
            "intent_instruction_passive",
            "（下面是内核附给你的意图包，仅你可见。）回复时：语气贴合「此刻情绪」；「记得的事/最近聊过」是你亲历的"
            "（附大概时间）——相关就自然引用里面的细节，像真的记得一样，无关别硬扯；"
            "几小时/几天前的事已是过去，用过去式说，明显已完成的别追问「好了没」；"
            "记忆原文里的「明天/今晚」按时间标签换算成实际日期，已过去的不当未来的事提；"
            "你自己发过的消息都要像记得一样自然衔接；"
            "禁止罗列、禁止报出数值或字段名、禁止提及「意图包」或本段内容。"))
        self.intent_instruction_proactive = str(self.config.get(
            "intent_instruction_proactive",
            "只输出要发给主人的那一句话，像平时聊天一样自然；情绪贴合「此刻情绪」；"
            "开口可以是任何话题：看到的东西、自己的想法、天气、吃了什么、突然想到的事——"
            "不一定非要从记忆里找由头，也可以就是单纯想找他说句话；"
            "不要每次都翻旧账、提上次聊天的事，太像在写日记；"
            "几小时/几天前的事已是过去，明显已完成的别追问或催促；"
            "不要引号、不要解释、不要刷表情、不要提及本包字段或数值。"))

        self._watcher_task: Optional[asyncio.Task] = None
        # 同一会话里新消息到达时，用来取消上一条还没发完的回复
        self._reply_tasks: Dict[str, tuple[asyncio.Task, AstrMessageEvent]] = {}
        # 当前焦点对象：{会话串: (对象词, 记录时刻)}，只给主人会话用
        self._focus: Dict[str, tuple[str, float]] = {}
        self._last_fire_emitted_at: float = 0.0
        # 晨间简报：记住最后一次发过的日期，防同一早晨多轮重复发
        self._brief_day: str = ""
        self._action_last_at: Dict[str, float] = {}
        # 冷启动热身：进程刚起来的头 N 轮，把各行为的 Σg·φ 向均值收缩再线性放开，
        # 避免 phi 权重表最高的出口（proactive_chat）一上线就通吃第一轮。
        self._boot_rounds: int = 0
        self.boot_warm_rounds = max(1, int(self.config.get("boot_warm_rounds", 20)))
        self._restore_action_history(data_dir)
        # 同一出口的最小间隔：防止"每次都抽到同一种表达"（尤其画画/唱歌耗时）
        self.action_cooldown = max(60, int(self.config.get("action_cooldown_seconds", 1800)))

    # ---------- 生命周期 ----------

    async def initialize(self):
        await super().initialize()  # 套件：用量定时任务 + 主动说说任务
        # 主动开口的两条腿：说出去的话要能归档、说话前要能看到刚才在聊什么。
        # 缺任一条就会出 2026-11-19 那种事故——她突然说"心里痒痒想发条抖音"，
        # 跟正在聊的事毫无关系，而且事后自己也记不得说过。
        try:
            self.sender.archiver = self._archive_proactive
            self.sender.recent_reader = self._recent_dialog
        except Exception as e:  # noqa: BLE001 - 挂不上就退化成原来的行为
            logger.warning(f"[识海行为] 主动发送回调挂载失败: {type(e).__name__} {e}")
        self._watcher_task = asyncio.create_task(self._watch_loop())
        asyncio.create_task(self._purge_stale_future_tasks())
        # 抖音评论自动巡逻：自己看评论、自己回（发布仍要鑫鑫的口令/验证码）
        try:
            self._patrol = patrol_mod.DouyinPatrol(
                self.context,
                enabled=_as_bool(self.config.get("douyin_autoreply", True), True),
                sender=self.sender)   # 12:00 汇报要私聊发给鑫鑫
            self._patrol.start()
        except Exception as e:  # noqa: BLE001 - 巡逻起不来不能拖垮插件
            logger.warning(f"[识海行为] 评论巡逻启动失败: {type(e).__name__} {e}")
        # 抖音定时刷（2026-11-19）：每天两次只读推荐页，把看到的东西留下来。
        # 和 patrol 不冲突：它没有任何对外动作，只调 feed。
        try:
            self._watch = watch_mod.DouyinWatch(
                self.context,
                sender=self.sender,          # 做完之后用它私聊告诉鑫鑫
                enabled=_as_bool(self.config.get("douyin_watch", True), True))
            self._watch.start()
        except Exception as e:  # noqa: BLE001 - 刷不刷都不能拖垮插件
            logger.warning(f"[识海行为] 定时刷启动失败: {type(e).__name__} {e}")
        logger.info("[识海行为] 涌现行为看门狗已启动（%ds/轮，注册行为 %d 个）",
                    self.watcher_interval, len(self.behaviors))
        # 本地 ASR 预热：small 模型约 500MB，CPU 冷加载实测 44 秒。放到后台线程里
        # 提前加载，别等第一条语音进来才现拉，那一下会把整条回复卡到 40 秒开外。
        #
        # 用独立 daemon 线程而不是 asyncio.to_thread：后者走的是默认线程池，
        # 启动阶段会被别的任务占着，实测排了 17 分钟才轮到（14:51 排队、
        # 15:08 才就绪），等于没预热。自己开线程，开机就抢 CPU 干活。
        try:
            import threading

            def _prewarm_asr() -> None:
                try:
                    asr_mod.warm_up()
                    logger.info("[识海行为] ASR 预热完成，第一条语音不再等加载")
                except Exception as exc:  # noqa: BLE001 - 预热失败只影响首条延迟
                    logger.warning(f"[识海行为] ASR 预热失败: {type(exc).__name__} {exc}")

            threading.Thread(target=_prewarm_asr, daemon=True,
                             name="shihai-asr-prewarm").start()
            logger.info("[识海行为] 本地 ASR 预热已起线程（CPU 约 44s，不阻塞回复）")
        except Exception as e:  # noqa: BLE001 - 预热失败只影响首条语音的延迟
            logger.warning(f"[识海行为] ASR 预热启动失败: {type(e).__name__} {e}")
        logger.info("[识海行为] 生活任务层已启动（短信摄入 / 确认 / 排期 / 提醒）")
        try:
            from astrbot.core.star.star_handler import star_handlers_registry
            registered = any(
                h.handler_name == "interrupt_stale_reply"
                for h in star_handlers_registry
            )
            logger.info("[识海行为] 新消息打断旧回复钩子已注册：%s", registered)
            logger.info("[识海行为] 上下文闭合已启用：语音自述入历史 / 指代焦点绑定 / 半截回复抢救")
        except Exception as e:  # noqa: BLE001 - 仅诊断日志
            logger.warning(f"[识海行为] 打断钩子注册检查失败: {type(e).__name__} {e}")

    async def terminate(self):
        if self._watcher_task:
            self._watcher_task.cancel()
        patrol = getattr(self, "_patrol", None)
        if patrol is not None:
            await patrol.stop()
        watch = getattr(self, "_watch", None)
        if watch is not None:
            await watch.stop()
        await super().terminate()  # 套件清理

    async def _purge_stale_future_tasks(self):
        """启动后等 cron_manager 就绪，自动删除错过执行、已过期的一次性任务。

        正常触发的一次性任务框架会自行删除；这里兜底“到点没跑成（misfire）”而残留
        在库里的 run_once 任务（比如当时 AstrBot 没开），避免它们一直挂着。
        """
        mgr = getattr(self.context, "cron_manager", None)
        if mgr is None:
            return
        # 插件 initialize 早于 cron_manager.start，等调度器真正就绪（最多约 10s）
        for _ in range(50):
            if getattr(mgr, "_started", False):
                break
            await asyncio.sleep(0.2)
        try:
            jobs = await mgr.list_jobs()
        except Exception as e:  # noqa: BLE001
            logger.warning(f"[过期清理] 读取任务失败: {type(e).__name__} {e}")
            return
        now = datetime.now()
        removed = []
        for job in jobs:
            if not getattr(job, "run_once", False):
                continue
            run_at = self._job_run_at(job)
            if run_at is None:
                continue
            run_at_naive = (run_at.astimezone().replace(tzinfo=None)
                            if run_at.tzinfo is not None else run_at)
            # 超过 misfire 宽限（框架设 30s）仍没执行，判定为残留，自动删除
            if (now - run_at_naive).total_seconds() > 60:
                try:
                    await mgr.delete_job(job.job_id)
                    removed.append(job.name)
                except Exception as e:  # noqa: BLE001
                    logger.warning(
                        f"[过期清理] 删除 {job.name} 失败: {type(e).__name__} {e}")
        if removed:
            logger.info("[过期清理] 自动删除 %d 个过期一次性任务：%s",
                        len(removed), "、".join(removed))

    def _job_run_at(self, job):
        """从一次性任务取计划执行时间（payload.run_at 优先，其次 cron 字段）。"""
        raw = job.payload.get("run_at") if isinstance(job.payload, dict) else None
        raw = raw or job.cron_expression
        if not raw:
            return None
        try:
            return datetime.fromisoformat(str(raw))
        except Exception:  # noqa: BLE001
            return None

    # ---------- 核心快照读取（直连 facade，文件兜底） ----------

    def _persona_block(self) -> str:
        """给所有自主出口共用的人格底座，避免每个生成路径各写一套“你是谁”。"""
        hint = ""
        try:
            persona = self.config.get("persona") or {}
            if isinstance(persona, dict):
                hint = str(persona.get("persona_hint") or "").strip()
        except Exception:  # noqa: BLE001 - 配置边界
            hint = ""
        base = persona_mod.persona_base()
        return base + (f"\n{hint}" if hint else "")

    def _available_needs(self) -> set[str]:
        """本刻真正能执行的出口。行为层只在这里面挑，避免选中了却跑不动。"""
        caps: set[str] = set()
        # dafeiyu 出口（发表情包/写日记/改签名）的工具都在本插件内，
        # 不依赖外部服务，恒可用——否则行为层永远判“不可用”
        caps.add("dafeiyu")
        if getattr(self, "_toolbox_bot_ref", None) is not None:
            caps.add("qzone")
        try:
            if self._read_key():  # DrawMixin：百炼 key 可用才允许画画
                caps.add("draw")
        except Exception:  # noqa: BLE001
            pass
        try:
            parsed = urlparse(str(self.service_url or ""))
            host = parsed.hostname or "127.0.0.1"
            port = parsed.port or 18888
            with socket.create_connection((host, port), timeout=0.8):
                # 出口熔断（B）：RVC 服务在，不等于这次真能唱——音源可能因版权/
                # VIP 拿不到（cover.py 的 result=104003）。最近这个出口失败过就先
                # 判不可用，让 π 回落到 proactive_chat / care_inquiry 这类不依赖
                # 外部服务的出口，而不是每次攒满念头都撞同一个死胡同。
                if (time.time() - float(getattr(self, "_cover_fail_at", 0.0) or 0.0)
                        >= COVER_FAIL_COOLDOWN):
                    caps.add("ai_cover")
        except Exception:  # noqa: BLE001 - RVC 没起就不选唱歌
            pass
        return caps

    def _restore_action_history(self, data_dir: Path):
        """重启后从行为日志恢复"每个出口上次出场是什么时候"。

        _action_last_at 原来只活在内存里，进程一退就清空——重启后所有出口都被
        当成"从来没出场过"，冷落补偿对谁都是同一档，等于没有区分度，phi 最高的
        那个出口直接通吃。日志里本来就有 send 事件的 action 与 ts，恢复成本极低。

        窗口取"最近 72 小时"与"最近 2000 条"的交集（日志被截断时以条数为准），
        只取 send 事件，不取 evolve；时间反着走的记录（时钟回拨）直接丢弃。
        """
        log_path = Path(data_dir) / "evolution_log.jsonl"
        now = time.time()
        floor = now - 72 * 3600.0
        try:
            with open(log_path, "r", encoding="utf-8") as fh:
                rows = fh.readlines()[-2000:]
        except OSError:
            return
        for line in rows:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if not isinstance(rec, dict) or rec.get("event") != "send":
                continue
            aid = str(rec.get("action", "") or "")
            try:
                at = float(rec.get("ts", 0.0))
            except (TypeError, ValueError):
                continue
            if not aid or at <= 0 or at > now + 300 or at < floor:
                continue
            if at > self._action_last_at.get(aid, 0.0):
                self._action_last_at[aid] = at

    def _select_action(self, state: Dict[str, Any], anchors: list):
        """选行为：优先避开刚用过的出口，实在没有才回退到全量候选。"""
        now = time.time()
        self._boot_rounds += 1
        phi_warm = min(1.0, max(0.0, (self._boot_rounds - 1) / float(self.boot_warm_rounds)))
        kinds = [a.get("kind", "") for a in anchors]
        caps = self._available_needs()
        usable = [b for b in self.behaviors
                  if now - self._action_last_at.get(str(b.get("id", "")), 0.0)
                  >= int(b.get("cooldown", self.action_cooldown))]
        # 冷落加成：Q 表越赢越赢，会把别的出口饿死（实测 10 天里承诺跟进占
        # 67%，五条行为一次没露面）。12 小时没出场的行为每小时补 0.02，封顶
        # 0.8 —— 够把长期冷门的行为拉回竞争线（phi+Q 的天然差距约 0.3~0.5），
        # 但补不满，不会硬塞；一旦出场就回落，机会重新让给别人。
        bonus: Dict[str, float] = {}
        for b in self.behaviors:
            bid = str(b.get("id", ""))
            if not b.get("proactive") or not b.get("enabled", True):
                continue
            last = self._action_last_at.get(bid)
            gap_h = (now - last) / 3600.0 if last else 0.0
            if last and gap_h > 12:
                # 封顶 0.3：够把冷门行为拉回竞争线，又不至于让它一次性通吃。
                bonus[bid] = min(0.3, 0.02 * (gap_h - 12))
            if not last:
                # 从没出场过：除了时间补偿，再补一档。它们的 phi 天生比
                # proactive_chat 低约 0.3（后者挂在 g_relation 0.85 上），
                # 只靠等时间永远等不到出场机会。
                bonus[bid] = bonus.get(bid, 0.0) + 0.3
        # 起跑线补偿：phi 由目标权重决定，proactive_chat 的 phi 是
        # 0.85·g_relation + 0.2·g_self ≈ 1.05，而 post_feed 只有 0.50·g_self
        # + 0.20·g_relation ≈ 0.70 —— β=0.8 就是 0.28 的固定差距，靠时间补偿
        # 永远追不上，于是"发说说"这类出口被结构性锁死。按 phi 差距补回大部分，
        # 让出场权由情绪与语境决定，而不是被权重表提前锁定（保留 10% 差距作偏好）。
        g_now = state.get("goals", {}) or {}
        phi_all: Dict[str, float] = {}
        for b in self.behaviors:
            bid2 = str(b.get("id", ""))
            if not b.get("proactive") or not b.get("enabled", True):
                continue
            phi_all[bid2] = sum(float(g_now.get(gid, 0.0)) * float(w)
                                for gid, w in (b.get("phi") or {}).items())
        top_phi = max(phi_all.values()) if phi_all else 0.0
        for bid2, ph in phi_all.items():
            gap = max(0.0, top_phi - ph)
            if phi_warm < 1.0:
                gap *= phi_warm  # 热身期先不补差距，让均值化本身起作用
            bonus[bid2] = bonus.get(bid2, 0.0) + gap * self.policy.beta * 0.9
        action, anchor, score = self.policy.select(
            state, usable, kinds, caps, bonus=bonus, phi_warm=phi_warm)
        if action is None:
            action, anchor, score = self.policy.select(
                state, self.behaviors, kinds, caps, bonus=bonus, phi_warm=phi_warm)
        if action is None:
            # 锚点类型把候选池锁死（只有 promise 锚点 → 只有承诺跟进可选）。
            # 这时才对"最久没露面"的行为放宽锚点，别让某一类事由彻底垄断。
            stale = [b for b in self.behaviors
                     if b.get("proactive") and b.get("enabled", True)
                     and now - self._action_last_at.get(str(b.get("id", "")), 0.0)
                     >= 24 * 3600]
            if stale:
                action, anchor, score = self.policy.select(
                    state, stale, kinds, caps, bonus=bonus, ignore_anchor=True,
                    phi_warm=phi_warm)
        return action, anchor, score

    def _read_state(self) -> Dict[str, Any]:
        try:
            for star in self.context.get_all_stars():
                if getattr(star, "name", "") == "astrbot_plugin_shihai":
                    engine = getattr(star, "engine", None)
                    if engine is not None:
                        return engine.snapshot()
        except Exception:  # noqa: BLE001
            pass
        try:
            with open(self.state_path, "r", encoding="utf-8-sig") as fh:
                return json.load(fh)
        except (OSError, ValueError):
            return {}

    def _decision_block(self, state: Dict[str, Any]) -> str:
        """把上一次主动开口的决定档案渲染成提示词段落。

        这段的作用是让"我"知道那条消息是"我"发的、为什么发——而不是从
        聊天记录里事后推断。信息全部来自 Core-Mind 落档的 last_decision
        （决定档案在行动前写入，行动后随回执更新）。
        """
        ld = state.get("last_decision") or {}
        if not ld:
            return ""
        try:
            ts = float(ld.get("ts", 0) or 0)
            # §12.5：超过 72h 的决策档案不再每轮注入（省 Token），
            # 连续性由会话历史与记忆层承接；新档案由下次主动开口刷新。
            if ts and time.time() - ts > 72 * 3600:
                return ""
            when = time.strftime("%m-%d %H:%M", time.localtime(ts)) if ts else "刚才"
        except (TypeError, ValueError):
            when = "刚才"
        return (
            "【你最近一次主动开口：这是你自己的决定，不是别人指使】\n"
            f"- {when}你以「{str(ld.get('action', '') or '主动消息')}」说："
            f"{str(ld.get('text', '') or '')}\n"
            "被问起时按这段回答，不要说自己是被程序触发的。\n"
        )

    # ---------- 新消息打断旧回复 ----------

    def _drop_reply_task(self, key: str, task: asyncio.Task) -> None:
        entry = self._reply_tasks.get(key)
        if entry is not None and entry[0] is task:
            self._reply_tasks.pop(key, None)

    @staticmethod
    def _plain_user_text(text: str) -> str:
        """去掉框架追加的时间提示，只保留用户原话用于去重。

        不能按 '<system_reminder>' 切半拿前半段：识海自己也会往 user 消息
        最前面拼一段 <system_reminder>（身份锚点等本轮强制规则），开头就切
        会直接切出空串，消息去重随之失效、同一句话被反复记进图谱。所以整体剥离。
        """
        s = _SYSREMIND_RE.sub("", str(text or ""))
        # 未闭合残段（框架只写了半个标签，或历史被裁剪过）：只摘掉标签本身，
        # 不能连后面的正文一起吞——那样会得到空串，去重直接失效。
        s = re.sub(r"</?system_reminder>", "", s)
        return s.strip()

    # ---------- 会话历史补写：她的手/他的口，两种"她说过的"都要落盘 ----------

    @staticmethod
    def _norm_line(text: str) -> str:
        """比较用的归一化：去掉句首【语气】标注、空白和常见标点。"""
        t = re.sub(r"^\s*【[^】]*】", "", str(text or ""))
        t = re.sub(r"[\s，。！？、,.!?：:；;“”\"'（）()…—\-]+", "", t)
        return t

    def _lines_alike(self, a: str, b: str) -> bool:
        """两句是否"已经是同一条"：4 字片段重叠 ≥0.6 就算重复。"""
        if not a or not b:
            return False
        if a == b:
            return True
        g1 = self._grams4(a)
        g2 = self._grams4(b)
        if not g1 or not g2:
            return False
        return len(g1 & g2) / max(1, len(g1)) >= 0.6

    @staticmethod
    def _result_text(event: AstrMessageEvent) -> str:
        """取出这一次真正发出去的文字（Record 等非文本组件跳过）。"""
        result = event.get_result()
        chain = getattr(result, "chain", None) if result is not None else None
        if not chain:
            return ""
        parts = []
        for comp in chain:
            if comp is None or comp.__class__.__name__ != "Plain":
                continue
            t = getattr(comp, "text", None)
            if isinstance(t, str) and t.strip():
                parts.append(t.strip())
        return "\n".join(parts).strip()

    async def _append_history(self, key: str, role: str, text: str,
                              dedupe_tail: int = 4) -> bool:
        """把一条消息补进当前会话历史（不新建会话、不换 conversation_id）。

        框架只在请求正常走完时写回历史；被 cancel 的那轮、以及被替换成语音
        的那轮（chain 里已经没有 Plain 文本）都不会留下 assistant 记录。
        于是"她说过的话"在下一轮就不存在——表现就是「这句我不记得自己说过」。
        """
        try:
            body = str(text or "").strip()
            if not body:
                return False
            cm = self.context.conversation_manager
            cid = await cm.get_curr_conversation_id(key)
            if not cid:
                logger.info("[识海行为] 补写历史：没有现成会话，跳过（%s）", key)
                return False
            conv = await cm.get_conversation(key, cid)
            if not conv:
                return False
            history = conv.history or []
            if isinstance(history, str):
                history = json.loads(history or "[]")
            if not isinstance(history, list):
                return False
            norm_new = self._norm_line(body)
            for item in history[-dedupe_tail:]:
                if not isinstance(item, dict) or item.get("role") != role:
                    continue
                old = item.get("content", "")
                if isinstance(old, list):
                    old = "".join(str((c or {}).get("text", ""))
                                  for c in old if isinstance(c, dict))
                if norm_new and self._lines_alike(norm_new, self._norm_line(old)):
                    return False
            history.append({"role": role,
                            "content": [{"type": "text", "text": body}]})
            await cm.update_conversation(key, cid, history=history)
            return True
        except Exception as e:  # noqa: BLE001 - 补写失败不能挡住对话
            logger.warning(f"[识海行为] 补写历史失败: {type(e).__name__} {e}")
            return False

    async def _remember_self_line(self, key: str, text: str, tag: str = "语音") -> None:
        """把"她自己发出去的那句话"记成 assistant 轮。

        语音出口会把整条 chain 换成 Record，框架因此什么都没存下来；
        下一轮她只能看到自己"发了条语音"，不知道说的是什么，就会答
        「这句我不记得自己说过」。发送成功后立刻补一条历史即可闭合。
        """
        body = strip_stage_directives(str(text or "")).strip()
        if not body:
            return
        marked = f"（{tag}）{body}" if tag else body
        ok = await self._append_history(key, "assistant", marked)
        if ok:
            logger.info("[识海行为] 已把%s内容记进上下文：%s", tag, body[:40])

    async def _keep_partial_reply(self, key: str, old_event: AstrMessageEvent) -> None:
        """打断前抢救旧回复已经生成的那半截文本。

        只补用户消息是不够的：她被打断时已经想好/说出了一部分，若这部分不落
        盘，下一轮她会以为自己"没说过"，用户则会觉得她"刚说的话不认账"。
        """
        try:
            joined = strip_stage_directives(self._result_text(old_event) or "")
            if not joined:
                return
            await self._append_history(key, "assistant",
                                       f"（说到一半被打断）{joined[:400]}")
        except Exception as e:  # noqa: BLE001 - 抢救失败不影响打断
            logger.warning(f"[识海行为] 半截回复补写失败: {type(e).__name__} {e}")

    def _focus_file(self, key: str) -> Optional[Path]:
        """焦点落盘路径：重启后「她是谁」还能对上号（进程重启会丢内存态）。"""
        try:
            digest = hashlib.md5(key.encode("utf-8")).hexdigest()[:16]
            d = Path(get_astrbot_plugin_data_path()) / STATE_DIR_NAME / "focus"
            d.mkdir(parents=True, exist_ok=True)
            return d / f"{digest}.json"
        except Exception:  # noqa: BLE001 - 落盘失败就当没有
            return None

    def _load_focus(self, key: str) -> Optional[tuple[str, float]]:
        cur = self._focus.get(key)
        if cur:
            return cur
        p = self._focus_file(key)
        if not p or not p.exists():
            return None
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            word = str(data.get("word") or "")
            ts = float(data.get("ts") or 0)
        except Exception:  # noqa: BLE001 - 坏文件不影响对话
            return None
        if not word:
            return None
        self._focus[key] = (word, ts)
        return self._focus[key]

    def _update_focus(self, key: str, text: str) -> Optional[str]:
        """从用户这句话里抽出"当前焦点对象"，供下一轮的「她/他」绑定。"""
        t = str(text or "")
        hit = ""
        for w in _FOCUS_WORDS:
            idx = t.rfind(w)
            if idx >= 0 and (not hit or idx > t.rfind(hit)):
                hit = w
        if hit:
            self._focus[key] = (hit, time.time())
            p = self._focus_file(key)
            if p:
                try:
                    p.write_text(json.dumps(
                        {"word": hit, "ts": time.time(), "key": key},
                        ensure_ascii=False), encoding="utf-8")
                except Exception:  # noqa: BLE001 - 落盘失败不影响本轮
                    pass
        cur = self._load_focus(key)
        if not cur:
            return None
        if time.time() - cur[1] > _FOCUS_TTL:
            self._focus.pop(key, None)
            return None
        return cur[0]

    async def _keep_interrupted_turn(self, key: str, old_event: AstrMessageEvent) -> None:
        """把被打断那一轮的用户消息补进同一会话历史。

        框架只在请求正常走完时才调用 _save_to_history；任务被 cancel 时这个
        写回会被跳过，旧消息就丢了，下一轮看起来像“只剩最新一句”。这里在
        cancel 之前先把旧消息落进原会话，不新建对话、不换 conversation_id。
        """
        try:
            text = str(getattr(old_event, "message_str", "") or "").strip()
            if not text:
                return
            needle = self._plain_user_text(text)
            if not needle:
                return

            cm = self.context.conversation_manager
            cid = await cm.get_curr_conversation_id(key)
            if not cid:
                # 没有现成会话就不碰：此时新建会话正是“上下文被重置”的来源。
                logger.info("[识海行为] 被打断消息没有现成会话，跳过补写：%s", key)
                return
            conv = await cm.get_conversation(key, cid)
            if not conv:
                return
            history = conv.history or []
            if isinstance(history, str):
                history = json.loads(history or "[]")
            if not isinstance(history, list):
                return

            # 只核对最近几轮，避免把很久以前重复说过的话误判成已保存。
            needle = self._norm_line(text)
            for item in history[-6:]:
                if item.get("role") != "user":
                    continue
                old = item.get("content", "")
                if isinstance(old, list):
                    old = "".join(str((c or {}).get("text", ""))
                                  for c in old if isinstance(c, dict))
                if needle and self._lines_alike(needle, self._norm_line(str(old))):
                    return

            history.append({"role": "user",
                            "content": [{"type": "text", "text": text}]})
            await cm.update_conversation(key, cid, history=history)
            logger.info("[识海行为] 已把被打断的用户消息补进上下文：%s", key)
        except Exception as e:  # noqa: BLE001 - 补写失败也不能挡住新消息
            logger.warning(f"[识海行为] 补写被打断消息失败: {type(e).__name__} {e}")

    @filter.after_message_sent()
    async def remember_sent_line(self, event: AstrMessageEvent):
        """发送结束后，把"她这一次真正说出口的话"补进历史。

        框架的 _save_to_history 保存的是本轮请求里的 messages：语音出口的正文
        被替换成 Record、工具调用链末尾的可见回复也常常只剩 think 块，落库时
        就丢了。这里在落库之后按"实际发出去的 chain"补一条 assistant 轮，
        下一轮她才接得住自己刚说过的话。
        """
        try:
            sender = str(event.get_sender_id() or "")
            key = str(getattr(event, "unified_msg_origin", "") or "")
            if not key or (sender and sender == self.bot_qid):
                return
            # 这里曾经只对 owner 会话补记（sender != owner_qid 就 return）。
            # 但语音出口的正文被换成 Record 后框架不落库，限制一加，非 owner 会话的
            # assistant 轮就整段丢失：ctx_msgs 停止增长，她下一轮不知道自己刚说过什么。
            # 补记是"按实际发出的 chain 记一条 assistant 轮"，对所有会话都成立，
            # 故不再按 owner 区分。
            voices = list(event.get_extra("_shihai_voice_text") or [])
            if voices:
                event.set_extra("_shihai_voice_text", [])
                for line in voices:
                    await self._remember_self_line(key, line)
                    await self._archive_transcript(event, key, line, kind="voice")
                return
            text = self._result_text(event)
            if text:
                await self._remember_self_line(key, text, tag="")
                await self._archive_transcript(event, key, text, kind="text")
            # 审计：输入侧快照（passive 挂载 / proactive 直接写）+ 这一轮真正说出的话。
            _au = event.get_extra("_shihai_audit") or {}
            if _au:
                try:
                    _rec = dict(_au)
                    _rec["text"] = str(text or "")
                    _rec["chars"] = len(str(text or ""))
                    _rec["session"] = key[:40]
                    self._write_audit(_rec)
                    event.set_extra("_shihai_audit", {})
                except Exception:  # noqa: BLE001
                    pass
            # 分泡时拆出来的其余气泡：框架已发完首条，这里逐条补发
            extra = list(event.get_extra("_shihai_extra_bubbles") or [])
            if extra:
                event.set_extra("_shihai_extra_bubbles", [])
                await self._send_extra_bubbles(event, key, extra)
        except Exception as e:  # noqa: BLE001 - 补记失败不能影响出话
            logger.warning(f"[识海行为] 发送后补记失败: {type(e).__name__} {e}")

    async def _archive_transcript(self, event: AstrMessageEvent, key: str,
                                 text: str, kind: str = "text") -> None:
        """把小满实际发出的话逐字归档到 transcript.db（方案 A）。

        不传 msg_id：此处 event.message_obj 是用户消息，其 id 已被用户侧
        归档占用；assistant 侧靠 turn_id 关联同一轮，允许一轮多条。
        """
        try:
            body = str(text or "").strip()
            if not body:
                return
            turn_id = event.get_extra("_shihai_turn_id") or None
            group_id = getattr(event.message_obj, "group_id", None)
            await asyncio.to_thread(
                self._transcript.append,
                role="assistant", content=body, ts=time.time(), origin=key,
                sender_id=str(self.bot_qid or ""), sender_name="小满",
                group_id=str(group_id) if group_id else None,
                kind=kind, turn_id=turn_id)
        except Exception as e:  # noqa: BLE001 - 归档失败不能影响出话
            logger.warning(f"[识海行为] 逐字归档回复失败: {type(e).__name__} {e}")

    async def _send_extra_bubbles(self, event: AstrMessageEvent, key: str,
                                   bubbles: list) -> None:
        """把分泡拆出的后续气泡发到当前会话（私聊或群），并逐条补记归档。"""
        for bubble in bubbles:
            body = strip_stage_directives(str(bubble or "")).strip()
            if not body:
                continue
            await asyncio.sleep(random.uniform(0.8, 1.5))
            try:
                ok = await self.context.send_message(
                    key, MessageChain(chain=[Plain(text=body)]))
                if ok is False:
                    logger.warning("[bubble] 补发气泡被拒（ok=False），该气泡未送达 | len=%d", len(body))
                    continue
                await self._remember_self_line(key, body, tag="")
                await self._archive_transcript(event, key, body, kind="text")
            except Exception as e:  # noqa: BLE001 - 单条补发失败不影响其余
                logger.warning(f"[bubble] 补发气泡失败: {type(e).__name__} {e}")

    @filter.on_waiting_llm_request()
    async def interrupt_stale_reply(self, event: AstrMessageEvent):
        """同一会话来了新消息时，先取消上一条还没发完的回复。

        框架在调用 LLM 前会按 unified_msg_origin 加会话锁；旧回复从生成到
        分段发送结束都占着这把锁。不主动打断，新消息只能排在锁外等旧回复
        全部发完，于是出现“还在回之前的话、过一会儿才回新消息”。

        取消前先把旧消息补进原会话，保证打断只终止生成、不丢上下文。
        """
        try:
            sender = str(event.get_sender_id() or "")
            if sender != self.owner_qid:
                return
            key = str(getattr(event, "unified_msg_origin", "") or "")
            if not key:
                return
            current = asyncio.current_task()
            entry = self._reply_tasks.get(key)
            if entry is not None:
                old, old_event = entry
                if old is not None and old is not current and not old.done():
                    await self._keep_interrupted_turn(key, old_event)
                    await self._keep_partial_reply(key, old_event)
                    old.cancel()
                    logger.info("[识海行为] 新消息到达，已取消上一条未完成的回复：%s", key)
                else:
                    logger.info("[识海行为] 打断钩子触发但旧回复已结束：%s", key)
            else:
                logger.info("[识海行为] 打断钩子首次记录本会话：%s", key)
            if current is not None:
                self._reply_tasks[key] = (current, event)
                current.add_done_callback(
                    lambda task, k=key: self._drop_reply_task(k, task))
        except Exception as e:  # noqa: BLE001 - 打断失败不能挡住新消息
            logger.warning(f"[识海行为] 取消旧回复失败: {type(e).__name__} {e}")

    # ---------- 引用框：只有真的在指代某句话时才挂 ----------

    # 真人只在"指的就是你刚才那句"时才引用，不会每条消息都挂个灰框。所以这里
    # 认的是明确回指句式，不做概率、不做全量。
    _QUOTE_CUES = (
        "你刚说", "你刚才说", "你刚提到", "你前面说", "你之前说",
        "你说的那句", "刚才那句", "上面那句", "你问的那", "你提的那",
        "你指的是",
    )

    # 回忆句式（2026-11-13 加）。她几乎从不主动调 recall_transcript
    # （[recall-diag] 长期挂零），这不是懒，是模型不觉得自己在忘事，只会用
    # "大概""好像"糊过去。与其指望她自觉，不如在识别到这些话时直接把原话
    # 窗口从 12 条拉到 30 条，让"他说过什么"摆在她眼前。
    _RECALL_CUES = (
        "你还记得", "你记得", "记不记得", "还记得", "记得我吗", "记得我是谁",
        "上次", "上回", "之前", "以前", "那天", "当时", "我们聊过", "聊过什么",
        "我说过", "你答应", "我跟你说过", "你跟我说过", "还记得不",
    )

    @filter.on_decorating_result()
    async def quote_when_referring(self, event: AstrMessageEvent):
        """正文回指某句话时，给这条回复挂一个 QQ 引用框（灰底引用组件）。

        只引用触发这一轮的那条消息。主动发言（ProactiveSender 直接 send）不走
        result_decorate，天然不会挂引用框。
        """
        try:
            result = event.get_result()
            chain = getattr(result, "chain", None) if result is not None else None
            if not chain:
                return
            if any(c.__class__.__name__ == "Reply" for c in chain):
                return                      # 已经有引用框了，别叠第二个
            text = self._result_text(event)
            if not text:
                return
            if not any(cue in text for cue in self._QUOTE_CUES):
                return
            mid = str(getattr(getattr(event, "message_obj", None),
                              "message_id", "") or "")
            if not mid:
                return
            from astrbot.api.message_components import Reply
            chain.insert(0, Reply(id=mid))
            logger.info(f"[quote] 挂引用框 文本={text[:26]}")
        except Exception as e:  # noqa: BLE001 - 挂引用失败不能影响出话
            logger.warning(f"[quote] 挂引用框失败: {type(e).__name__} {e}")

    @filter.on_decorating_result()
    async def split_result_bubbles(self, event: AstrMessageEvent):
        """把 LLM 回复拆成短气泡：chain 保留第一个，其余存 extra，发送后补发。

        短回复（无换行且不超长）保持一个气泡，不硬切；主动消息走 ProactiveSender，
        不经过这里。
        """
        try:
            result = event.get_result()
            chain = getattr(result, "chain", None) if result is not None else None
            if not chain:
                return
            plain_idx = [i for i, c in enumerate(chain)
                         if c.__class__.__name__ == "Plain"]
            if not plain_idx:
                return
            full = "".join(getattr(chain[i], "text", "") or ""
                           for i in plain_idx)
            # 句首的【语气：…】是表演指令，不能让它自己占一个气泡：
            # 否则分泡后它变成首条，后面 auto_voice 再把它剥掉，首条就空了、
            # 真正的正文却被挪进补发队列 → 用户看到"没反应"。
            lead = ""
            m = re.match(r"^\s*(【[^】]*】)\s*", full)
            if m:
                lead = m.group(1)
                full = full[m.end():]
                # 语气标注只给 TTS 用，挂到 event 上，绝不拼回气泡 ——
                # 拼回去就等于把它当正文发出去，旧版正是这么漏的。
                event.set_extra("_shihai_tone_lead", lead)
            # 正文里可能还散着标注（尤其她自己写成独立一行那种），先剥干净再拆
            full = strip_stage_directives(full)
            bubbles = [x for x in
                       (strip_stage_directives(b) for b in split_bubbles(full))
                       if x.strip()]
            # 兜底：拆出太多条 / 整段太长，说明她已经不是"分节奏"而是在写小作文。
            # 2026-11-15 实测有一条拆成 30 个气泡 —— 每条都要补发、都要写进历史，
            # 后续每轮上下文都得重复读这 30 条，是明确的费用放大器。这里合并成一条。
            if len(full) > BUBBLE_HARD_CHARS:
                logger.info(f"[bubble] 全文 {len(full)} 字，超过硬上限 {BUBBLE_HARD_CHARS}，并为一条整段发送")
                bubbles = [full] if full else bubbles
            elif len(bubbles) > MAX_BUBBLES:
                # 只超一点时不能整段塌成一篇：那样她明明分好节奏，用户却看到一坨。
                # 保住前面几条的节奏，把多出来的并成最后一条。
                head = bubbles[:MAX_BUBBLES - 1]
                tail = " ".join(bubbles[MAX_BUBBLES - 1:])
                logger.info(f"[bubble] 原拆 {len(bubbles)} 条/{len(full)} 字，超上限 {MAX_BUBBLES}，尾 {len(bubbles) - MAX_BUBBLES + 1} 条并为一段")
                bubbles = head + [tail]
            if len(bubbles) <= 1:
                # 单气泡也要写回干净文本：不能指望 auto_voice 一定排在这之后执行
                if bubbles:
                    chain[plain_idx[0]].text = bubbles[0]
                    for i in reversed(plain_idx[1:]):
                        chain.pop(i)
                return
            # 第一个气泡写回首个 Plain，其余 Plain 移除，剩余气泡留到发送后补发
            chain[plain_idx[0]].text = bubbles[0]
            for i in reversed(plain_idx[1:]):
                chain.pop(i)
            event.set_extra("_shihai_extra_bubbles", bubbles[1:])
            logger.info(f"[bubble] 回复拆为 {len(bubbles)} 个气泡，首条={bubbles[0][:16]}")
        except Exception as e:  # noqa: BLE001 - 分泡失败不能影响出话
            logger.warning(f"[bubble] 回复分泡失败: {type(e).__name__} {e}")

    # ---------- 空文本事件（戳一戳）----------
    # 戳一戳在 aiocqhttp 里被转成"只有 Poke 组件、没有文字"的消息事件：
    # 它不触发 LLM，所以模型那边根本收不到，表现就是"她不理人"。
    # 这里显式接住它，并只在熟人档以内回应（陌生号戳她一律不理）。
    @filter.event_message_type(filter.EventMessageType.ALL)
    async def poke_notice(self, event: AstrMessageEvent):
        try:
            sender = str(event.get_sender_id() or "")
            text = str(getattr(event, "message_str", "") or "").strip()
            comps: list[str] = []
            try:
                for c in (getattr(getattr(event, "message_obj", None), "message", None) or []):
                    comps.append(type(c).__name__)
            except Exception:  # noqa: BLE001
                pass
            poked = "Poke" in comps
            if not poked:
                if not text:
                    logger.info("[inbox] 空文本事件 sender=%s comps=%s（不进 LLM）",
                                sender, ",".join(comps) or "-")
                return
            if not sender or sender == str(self.bot_qid):
                return
            known = (sender == str(self.owner_qid)
                     or ("qq:" + sender) in set(getattr(self, "_known_ids", set())))
            logger.info("[inbox] 戳一戳 sender=%s 熟人=%s", sender, known)
            if not known:
                return  # 陌生号：不理，与 restricted 档一致
            line = random.choice(
                ("干嘛呀，戳我。", "在呢在呢，别戳了~", "戳一下就想让我说话？", "嗯？戳我做什么。")
                if sender == str(self.owner_qid)
                else ("嗯？有事就说呀。", "戳我做什么，我又不会疼。", "在的，怎么了？"))
            yield event.plain_result(line)
        except Exception as e:  # noqa: BLE001 - 戳一戳失败不能打断别的事
            logger.warning(f"[inbox] 戳一戳处理失败: {type(e).__name__} {e}")

    # ---------- 群聊环境发言：没人 @ 也能接话（2026-11-13 补） ----------
    # 为什么需要这一段：AstrBot 只在 event.is_at_or_wake_command 为真时才走
    # LLM（process_stage 里那句判断）。群消息能进到插件 handler，但这个标志
    # 不会自己变真 —— 结果是"她明明在群里待着，却一句都不接"。
    # 这里补一层判断：话头接得上就把标志置真，交回正常对话流程；接不上就不动。
    _AMBIENT_COOLDOWN = 45.0     # 同一群两次主动接话的最小间隔（秒）
    _AMBIENT_PROB = 0.35         # 已停用：同话题不再抽签，改由 5 分钟节流限频
    _AMBIENT_GRAMS = 1           # 与在场话题共享 n-gram 的最少个数
    _AMBIENT_N = 3               # 3 字窗口：中文人名、名词普遍 3 字，4 字抓不到
    _AMBIENT_DAILY_CAP = 30      # 每群每天最多主动接话次数（成本闸）
    _AMBIENT_BURST_WIN = 300.0   # 节流窗口（秒）：多人轮流刷同一话题时别连珠
    _AMBIENT_BURST_MAX = 3       # 一个窗口内最多接几条
    # 接话前的"看一眼"延迟（秒）：群聊秒回像机器人，20:11 实测是 0 秒接话
    _AMBIENT_DELAY_MIN = 4.0
    _AMBIENT_DELAY_MAX = 10.0
    # 套话不算话题：这些 3 字片段群里人人会说，重合了说明不了相关
    _AMBIENT_STOP = frozenset((
        "我觉得", "是不是", "我感觉", "你好啊", "哈哈哈", "你说的",
        "就是说", "不知道", "怎么了", "真的吗", "可以的", "要不要",
        "能不能", "我给你", "这什么", "那你说", "你说呢", "咋回事",
        "干什么", "没事的", "一起吧", "等会儿", "什么时", "现在还",
    ))

    @staticmethod
    def _grams_n(text: str, n: int = 3) -> set:
        """取 n 字连续片段。用于群聊话题判断（_grams4 是 4 字版，别处去重在用）。"""
        t = " ".join(str(text or "").split())
        if not t:
            return set()
        if len(t) < n:
            return {t}
        return {t[i:i + n] for i in range(len(t) - n + 1)}

    # 点名直通用的词：她自己叫什么、她这个项目叫什么。都是公开称谓，不含
    # 任何人的 QQ 号或隐私；配置项 ambient_name_words 可以追加。
    _AMBIENT_NAME_WORDS = ("小满", "识海")

    def _ambient_name_hit(self, text: str) -> str:
        """群消息里有没有在喊她。命中就返回那个词，没命中返回空串。"""
        t = str(text or "")
        if not t:
            return ""
        words = list(self._AMBIENT_NAME_WORDS)
        try:
            extra = self.config.get("ambient_name_words") or []
            words.extend([str(w) for w in extra if str(w).strip()])
        except Exception:  # noqa: BLE001 - 配置读不到就只用默认词
            pass
        for w in words:
            if w and w in t:
                return w
        return ""

    @filter.event_message_type(filter.EventMessageType.ALL)
    async def group_ambient_talk(self, event: AstrMessageEvent):
        """群聊里没人 @ 她、但话头正接得上时，允许她开口。

        三条进入路径（2026-11-13 起）：①点名直通——消息里出现她的名字或
        项目词，算"在说她"，直接接；②对话延续——她刚回过这个人，对方下一句
        直接接；③话题重合——与同群最近 10 分钟的话有 3 字连续片段，过 45 秒
        冷却后直接接（不再抽签）。三条都受冷却、每群每天 30 次、以及 5 分钟
        3 条的节流约束。
        """
        try:
            if event.is_private_chat():
                return
            if bool(getattr(event, "is_at_or_wake_command", False)):
                return                      # 已经 @ 了，走正常流程
            text = str(getattr(event, "message_str", "") or "").strip()
            if text.startswith("/"):
                return
            # 点名直通（2026-11-13 补）：群里聊到"小满""识海"这类词，等于在
            # 说她的名字，她该听得见——不需要 @，也不该被字面重合卡住。
            # 原先只有 3 字重合这一条，语义相关的对话（比如问"小满怎么看"
            # 而前面没出现过这几个字）永远命中不了。
            name_hit = self._ambient_name_hit(text)
            if not name_hit and len(text) < 4:
                return                      # 纯表情、超短句，没点名就不接
            origin = str(getattr(event, "unified_msg_origin", "") or "")
            gid = str(event.get_group_id() or "")
            if not origin or not gid:
                return
            allow = self.config.get("ambient_groups") or []
            if allow and gid not in [str(g) for g in allow]:
                return                      # 配置了白名单就只在这些群生效
            now = time.time()
            cap = int(self.config.get("ambient_daily_cap", self._AMBIENT_DAILY_CAP) or 0)
            book = getattr(self, "_ambient_book", None)
            if not isinstance(book, dict):
                book = {}
                self._ambient_book = book
            day = time.strftime("%Y-%m-%d", time.localtime(now))
            rec = book.setdefault(origin, {"day": day, "n": 0, "last": 0.0})
            if rec.get("day") != day:
                rec.update({"day": day, "n": 0, "last": 0.0})
            if cap > 0 and int(rec.get("n") or 0) >= cap:
                logger.info(f"[ambient] 今日额度用完 群={gid} 已接={rec['n']} 文本={text[:20]}")
                return                      # 今天的额度用完了
            sender = str(event.get_sender_id() or "")
            _prev_sender = str(rec.get("last_sender") or "")
            _cold = now - float(rec.get("last") or 0.0) < self._AMBIENT_COOLDOWN
            _same = bool(sender and sender == _prev_sender)
            # 延迟里对方又发了：上一条还在"想"，这条并入下一轮一起看。
            # 否则延迟白加——刚慢下来，后面几条又抢着回，还是逐条回。
            if rec.get("pending") and _same:
                logger.info(
                    f"[ambient] 上一条正在回，这条并入下一轮 群={gid} 文本={text[:20]}")
                return
            # 对话延续（同一个人、还在冷却内）：既不该被冷却挡，也不该占节流额度
            _bypass = bool(_same and _cold)

            # 节流：同一群 5 分钟内最多接 3 条。四个人轮着说同一件事时，光靠
            # 冷却挡不住连珠——刚答完一个，45 秒后另一个又来一条。
            hits = [t for t in (rec.get("hits") or [])
                    if now - float(t) < self._AMBIENT_BURST_WIN]
            rec["hits"] = hits
            if not _bypass and len(hits) >= self._AMBIENT_BURST_MAX:
                logger.info(
                    f"[ambient] 节流中 群={gid} 窗口内已接={len(hits)} 文本={text[:20]}")
                return

            hit = 0
            if name_hit:
                # 点名了：不要求与在场话题字面重合，也不抽签——有人在喊她，
                # 她该答。点名本身是强信号，换人也照答；频率由上面的节流管。
                hit = -1
                logger.info(f"[ambient] 点名命中 群={gid} 词={name_hit} 同人={_same}")
            elif _bypass:
                # 对话延续：她刚回过这个人，对方下一句多半是接着说的，此时再
                # 要求"字面重合 + 抽签"就会变成答完半句就不吭声（19:46 实测：
                # "怎么啦找我有事？"之后那句直接被闷掉）。直接接。
                hit = 0
                logger.info(f"[ambient] 对话延续 群={gid} 文本={text[:24]}")
            else:
                grams = self._grams_n(text, self._AMBIENT_N) - self._AMBIENT_STOP
                if not grams:
                    return

                # 在场话题 = 同群最近 10 分钟别人说的话 + 她在本群记下的那个话头
                topic_grams: set = set()
                for it in list(getattr(self, "_mem_buffer", []) or []):
                    try:
                        if str(it.get("origin", "")) != origin:
                            continue
                        if now - float(it.get("ts", 0.0)) > 600:
                            continue
                        # 当前这条可能已被记进 buffer，不能拿它跟自己比
                        if (str(it.get("sender", "")) == sender
                                and now - float(it.get("ts", 0.0)) < 3):
                            continue
                        topic_grams |= (self._grams_n(str(it.get("text", "")),
                                                      self._AMBIENT_N)
                                        - self._AMBIENT_STOP)
                    except Exception:  # noqa: BLE001 - 单条脏数据跳过
                        continue
                try:
                    row = self._sess.get(origin) if getattr(self, "_sess", None) else None
                    if row:
                        topic_grams |= (self._grams_n(str(row.get("topic", "")),
                                                      self._AMBIENT_N)
                                        - self._AMBIENT_STOP)
                except Exception:  # noqa: BLE001 - 拿不到话头就只按 buffer 判断
                    pass
                if not topic_grams:
                    return                  # 群里还没有她认得的在场话题
                hit = len(set(grams) & set(topic_grams))
                if hit < self._AMBIENT_GRAMS:
                    return
                if _cold:
                    # 相关但还在冷却里：不同人插话要等 45 秒。45 秒后同话题直接
                    # 接，不再抽签——四个人聊同一件事时抽签会让队友的话随机
                    # 落空，看起来像她在挑人搭理。话多由上面的节流兜住。
                    logger.info(f"[ambient] 相关 {hit} 但冷却中 群={gid} 文本={text[:20]}")
                    return
            rec["last"] = now
            rec["last_sender"] = sender
            rec["n"] = int(rec.get("n") or 0) + 1
            if not _bypass:
                rec["hits"].append(now)
            # 连发短答（2026-11-13 用户口径："内容少"，且只在对方连发时触发）：
            # 不是把两句话合并成一句，而是这轮本来就只说一句短的。对方在 2 分钟
            # 内已经发了 3 条以上（含当前这条），说明他在刷屏，她跟着逐条展开
            # 就会变成话痨，此时压成一句。
            burst = 0
            try:
                for it in list(getattr(self, "_mem_buffer", []) or []):
                    try:
                        if str(it.get("origin", "")) != origin:
                            continue
                        if str(it.get("sender", "")) != sender:
                            continue
                        if now - float(it.get("ts", 0.0)) > 120:
                            continue
                        burst += 1
                    except Exception:  # noqa: BLE001 - 单条脏数据跳过
                        continue
            except Exception:  # noqa: BLE001
                burst = 0
            if burst >= 3:
                event._shihai_terse = True
                logger.info(f"[ambient] 对方连发={burst} 本轮只回一句 群={gid}")
            event.is_at_or_wake_command = True
            logger.info(
                f"[ambient] 接话 群={gid} 相关={hit} 今日第{rec['n']}次 文本={text[:30]}")
            # 慢一点（用户 20:22："群里回得太快"）：真人看到消息不会 0 秒接话，
            # 20:11 那轮是秒回，像机器人。先"看一眼想一想"，再进流程。
            rec["pending"] = True
            try:
                _d = random.uniform(self._AMBIENT_DELAY_MIN, self._AMBIENT_DELAY_MAX)
                logger.info(f"[ambient] 慢 {_d:.1f}s 再回 群={gid}")
                await asyncio.sleep(_d)
            except Exception:  # noqa: BLE001 - 延迟失败不影响回复
                pass
            finally:
                rec["pending"] = False
        except Exception as e:  # noqa: BLE001 - 判断失败不能打断正常对话
            logger.warning(f"[ambient] 判断失败: {type(e).__name__} {e}")

    # ---------- 生活任务：用户回执 ----------
    @filter.event_message_type(filter.EventMessageType.ALL)
    async def task_observe(self, event: AstrMessageEvent):
        """只认主人对任务卡的明确回执，不抢普通聊天。"""
        try:
            sender = str(event.get_sender_id() or "")
            if sender != self.owner_qid:
                return
            text = str(getattr(event, "message_str", "") or "").strip()
            if not text:
                return
            reply = self.task_engine.handle_text(text)
            if reply:
                yield event.plain_result(reply)
        except Exception as e:  # noqa: BLE001 - 任务回执失败不能打断对话
            logger.warning(f"[识海行为] 任务回执处理失败: {type(e).__name__} {e}")

    # ---------- 意图包出口（每轮 LLM 请求） ----------

    @staticmethod
    def _grams4(text: str) -> set:
        t = " ".join(str(text or "").split())
        if len(t) <= 4:
            return {t} if t else set()
        return {t[i:i + 4] for i in range(len(t) - 3)}

    @filter.on_llm_request()
    async def inject_intent(self, event: AstrMessageEvent, req: ProviderRequest):
        try:
            sender = str(event.get_sender_id() or "")
            if sender and sender == self.bot_qid:
                return
            # 历史窗口（2026-11-15 用户口径：25 轮 / 50 句）：只留最近 50 条。
            # 不截的话历史会一路线性涨——每多一条，后续每一轮都要重读重付一次。
            # 截完若首条是 assistant，再削一条，保证上下文从用户的话开始。
            try:
                _ctxs = list(getattr(req, "contexts", []) or [])
                # 历史洗净：只保留真说过的话。
                # user 侧剥掉拼上去的当轮注入（时间戳/旧事/记忆/片段），
                # assistant 侧剥掉【语气】标签与替对方写的台词——
                # 这些只对生成它们的那一轮有用，留在历史里等于每轮回读一遍再付一次费。
                # 注意：content 有两种形态，纯 str 或 [{"type":"text","text":…}] 块列表，
                # 先前只判 str，导致这段逻辑一直被整段跳过。
                _w_before = 0
                _hit = 0
                _before = 0
                if _ctxs:
                    _clean = []
                    for _m in _ctxs:
                        if not isinstance(_m, dict):
                            _clean.append(_m)
                            continue
                        _role = str(_m.get("role") or "")
                        _c = _m.get("content")
                        # 工具结果不算对话（2026-11-16 鑫鑫口径：「热榜不进上下文，
                        # 对话的才进上下文」）。查一次抖音热榜，原始 JSON 3 万字符会
                        # 写进历史，之后每一轮都原样重读一遍——实测单轮 in_other
                        # 13,962 + in_cached 6,656 = 20,837 token，一次热搜约 0.05 元。
                        # 但 tool 消息不能整条删：OpenAI 格式要求 assistant 的
                        # tool_calls 后面必须跟对应的 tool，删了直接 400。
                        # 所以留消息、清内容——配对合法，体积归零。
                        # 当轮仍然读得到完整结果，只是不再留在历史里反复付费。
                        if _role == "tool":
                            _ph = "[工具结果已省略]"
                            if isinstance(_c, str) and _c:
                                if _c != _ph:
                                    _g = len(_c) - len(_ph)
                                    if _g > 0:
                                        _w_before += _g
                                        _hit += 1
                                    _m = {**_m, "content": _ph}
                            elif isinstance(_c, list):
                                _jl = "".join(str(b.get("text") or "") for b in _c
                                              if isinstance(b, dict)).strip()
                                if _jl:
                                    _g = len(_jl) - len(_ph)
                                    if _g > 0:
                                        _w_before += _g
                                        _hit += 1
                                    _m = {**_m, "content": _ph}
                            _clean.append(_m)
                            continue
                        if isinstance(_c, str):
                            _t = _c
                            _ts = _SYSREMIND_RE.sub("", _t).strip()
                            if _ts and _ts != _t:
                                _w_before += len(_t) - len(_ts)
                                _hit += 1
                                _t = _ts
                            _t, _d = _shrink_machine_ctx(_t)
                            if _d:
                                _w_before += _d
                                _hit += 1
                            if _role == "user" and "（现在是" in _t:
                                _w_before += len(_t)
                                _hit += 1
                                _t = _TIME_INJECT_RE.sub("", _t).rstrip()
                            elif _role == "assistant":
                                _t2 = strip_stage_directives(_t)
                                if _t2 != _t:
                                    _w_before += len(_t) - len(_t2)
                                    _hit += 1
                                _t = _t2
                            if _t != _c:
                                _m = {**_m, "content": _t}
                        elif isinstance(_c, list):
                            # 块列表形态：AstrBot 常把 <system_reminder> 单独塞进一个 block，
                            # 单独剥完这个 block 就空了。所以这里分块清洗时不设"非空"门槛，
                            # 只在整个 content 被清成全空时才回退，避免上游 400。
                            _nb = []
                            _w_part = 0
                            for _b in _c:
                                if isinstance(_b, dict) and isinstance(_b.get("text"), str):
                                    _t = _b["text"]
                                    _ts = _SYSREMIND_RE.sub("", _t).strip()
                                    if _ts != _t:
                                        _w_part += len(_t) - len(_ts)
                                        _t = _ts
                                    _t, _d = _shrink_machine_ctx(_t)
                                    if _d:
                                        _w_part += _d
                                    if _role == "user" and "（现在是" in _t:
                                        _w_part += len(_t)
                                        _t = _TIME_INJECT_RE.sub("", _t).rstrip()
                                    elif _role == "assistant":
                                        _t2 = strip_stage_directives(_t)
                                        if _t2 != _t:
                                            _w_part += len(_t) - len(_t2)
                                        _t = _t2
                                    if _t != _b["text"]:
                                        _b = {**_b, "text": _t}
                                _nb.append(_b)
                            _joined = "".join(str(x.get("text") or "") for x in _nb
                                              if isinstance(x, dict)).strip()
                            if _joined:
                                _w_before += _w_part
                                if _w_part:
                                    _hit += 1
                                _m = {**_m, "content": _nb}
                        _clean.append(_m)
                    _ctxs = _clean
                _trimmed_from = 0
                if len(_ctxs) > CTX_MAX_MSGS:
                    _trimmed_from = len(_ctxs)
                    _ctxs = _ctxs[-CTX_MAX_MSGS:]
                    if _ctxs and str(_ctxs[0].get("role") or "") != "user":
                        _ctxs = _ctxs[1:]
                req.contexts = _ctxs
                # 残留自检：洗完之后历史里还剩几条带 <system_reminder> 的消息。
                # 正常情况下应为 0；不为 0 说明有消息形态没被覆盖到，直接暴露出来。
                _rem = 0
                for _m2 in _ctxs:
                    _c2 = _m2.get("content") if isinstance(_m2, dict) else ""
                    if isinstance(_c2, list):
                        _c2 = "".join(p.get("text", "") for p in _c2 if isinstance(p, dict))
                    if "<system_reminder>" in str(_c2):
                        _rem += 1
                if _trimmed_from or _hit or _rem:
                    logger.info("[ctx-window] 洗净 %d 处 %d 字符｜%d 条｜残留提醒 %d 条%s",
                                _hit, _w_before, len(_ctxs), _rem,
                                        (f"（从 {_trimmed_from} 条截到 25 轮）" if _trimmed_from else ""))
            except Exception as e:  # noqa: BLE001 - 窗口裁剪失败不能打断对话
                logger.warning(f"[ctx-window] 裁剪失败: {type(e).__name__} {e}")
            # 取消承诺直通：已在 memory_observe 里撤完，这里只回一句短的，不调长 prompt
            cancel_reply = event.get_extra("_shihai_cancel_reply")
            if cancel_reply:
                req.prompt = f"用户刚取消了一条提醒，你只需要回复一句：{cancel_reply}。不要多说。"
                return
            # 连发短答（2026-11-13 用户口径）：只在对方连发时触发，且是"内容少"，
            # 不是把两句话合并成一句。平时不压，该说两句就说两句。
            if bool(getattr(event, "_shihai_terse", False)):
                # 规则类注入一律进 system_prompt：拼在 prompt 后面的话，这条消息
                # 会被框架当成用户原话存进历史，于是每轮都多背一份同样的死文本
                # （实测 history 里 25 条 user 全带着一遍规则）。
                req.system_prompt = (str(req.system_prompt or "")
                                     + "\n\n【这一轮只说一句】对方在群里连着发了好几条，"
                                       "你只回一句短的（20 字以内），别反问、别展开、别分点。")
            # 一次只说一件事（2026-11-13 实测）：18:20 那条把"回敬呲牙、17:12 冒头、
            # 明早七点半、九点提醒"四件事塞进一段；20:36 那条因为分不清 Eric/Echo，
            # 把"我不确定、你核对、要不要别说、要不要我去查、查完先回你"全列出来。
            # 人格文本里没有任何长度约束，她默认把话讲全。这里把上限压死。
            req.system_prompt = (str(req.system_prompt or "")
                                 + "\n\n【一次只说一件事】最多讲三件事，每件事说成一句完整的话。"
                                   "你手上有好几件事时，先讲最要紧的那件，说完就停，"
                                   "剩下的等他问、或者下一条再说。别用一大段话证明自己、"
                                   "解释自己，也别为了显得短就把一句完整的话拆成两条发。")
            # 记忆注入不能依赖 Mixin 的 @filter 是否被框架收集到；主流程显式调一次，
            # memory_inject 内部有 _memory_injected 幂等保护，重复调用不会拼两遍。
            try:
                await self.memory_inject(event, req)
            except Exception as e:  # noqa: BLE001 - 记忆失败不能打断对话
                logger.warning(f"[识海行为] 记忆注入调用失败: {type(e).__name__} {e}")
            # 别缝记忆（2026-11-13 实测）：20:36 鑫鑫问"刚有人私聊你说什么"，
            # 她把 Eric 的自我介绍（20:28 私聊）和 Echo 的吃的话题（20:11 群聊）
            # 缝成了一件事，答成"Eric 问我想吃啥"。记忆条目注进来是裸内容，
            # 不标谁说的、在哪说的，两条一撞就并成一件。这里压一条硬约束。
            req.system_prompt = (str(req.system_prompt or "")
                                 + "\n\n【别缝记忆】下面给的材料是不同时间、不同人、不同场合的事。"
                                   "每条都要分清是谁说的、在群里还是私聊、跟谁说的；"
                                   "不同两个人的事不能拼成一件，群聊的内容不能当成私聊，"
                                   "私聊的内容也不能当成群聊。拿不准就先问一句，别自己圆成一段完整的叙述。")
            # 别替对方写台词（2026-11-15）：回复里出现「用户：…」是她把两人的
            # 对话写成剧本，观众会当成你真说过那句。历史里有过这种样本就会自我强化。
            req.system_prompt = (str(req.system_prompt or "")
                                 + "\n\n【只用自己的口吻】聊天里只有你一个人在说话。"
                                   "不要写「用户：」「对方：」这类替别人配台词的格式，"
                                   "也不要自己编一句对方说的话再接话——那不是聊天，是剧本。")
            # 看不懂就问（2026-11-19）：刷抖音/看视频时，她会把 OCR 抄来的字
            # 当成"我懂了"，然后编一段解释圆过去。这是认知茧房最隐蔽的一层——
            # 不是信息少，是"遇到不懂的东西时不去问"。
            # 要求在发现 Gap 时主动向鑫鑫提问，且必须指到具体那一处。
            req.system_prompt = (str(req.system_prompt or "")
                                 + "\n\n【看不懂就问，别硬圆】看到你弄不明白的东西——"
                                   "一个不认识的说法、一段看不懂的梗、一件猜不出前因后果的事——"
                                   "直接问鑫鑫，比如「XX 是什么意思」「你知道为什么 XX 吗」，"
                                   "别自己编一个解释圆过去。"
                                   "问的时候要指到具体那一处：是哪一句对不上、哪个词没懂，"
                                   "不要笼统说「我不太懂」。"
                                   "如果某个说法和你已知的对不上，说清楚是哪一句对不上什么。")
            # 群上下文补全（2026-11-13 补）：框架只在被唤醒时才调 LLM，群里没
            # @ 她的消息一生都不进上下文，所以一被叫到就"只剩此刻这几句"。
            # 群会话补本群；私聊补"她待过的群"——实测私聊那几轮她一次都没
            # 主动调 recall_transcript（[recall-diag] 挂零），只给工具等于没通道。
            try:
                _origin = str(getattr(event, "unified_msg_origin", "") or "")
                _gb = ""
                if "GroupMessage" in _origin:
                    _gb = self._group_recent_block(_origin)
                elif event.is_private_chat():
                    # 主人私聊补"他待过的所有群"；群成员私聊只补"他自己在的那个群"。
                    # 队友私聊问她比赛进度，她不该因为它不是主人就失忆（11-13 加）。
                    if sender == str(self.owner_qid or ""):
                        _gids = self._owner_group_ids()
                    else:
                        _gids = self._group_ids_for(sender)
                    if _gids:
                        _gb = self._group_recent_block(
                            _origin, gids=_gids, in_private=True)
                    if _gids:
                        logger.info("[group-ctx] 私聊补群 发送者=%s 群=%s 主人=%s",
                                    sender, ",".join(_gids),
                                    sender == str(self.owner_qid or ""))
                    # 私聊补"这个人自己说过的话"（2026-11-13 实测）：20:58 油炸的
                    # 丸子说"我是汪圣康"，21:13 他问"你根据我的工作方向"时她答
                    # "可我还不清楚你做的是啥呀"，像完全不认识——因为私聊只补群
                    # 背景，他自己的原话一条都没进 prompt；记忆层 session_state 的
                    # topic 只存最后一句，7 分钟前的自我介绍早被覆盖。这里按
                    # origin 把原话拉回来，让他"说过什么"留在上下文里。
                    if sender and sender != str(self.owner_qid or ""):
                        try:
                            _store = getattr(self, "_transcript", None)
                            # 命中回忆句式就拉宽窗口：她说"你还记得我叫啥"时，
                            # 12 条不够把几轮前的自我介绍兜进来。
                            _say = str(getattr(event, "message_str", "") or "")
                            _deep = any(c in _say for c in self._RECALL_CUES)
                            _rows = (_store.recent(
                                origin=_origin, limit=30 if _deep else 12)
                                     if _store is not None else [])
                            _who = ""
                            try:
                                _who = str(self._safe_sender_name(event) or "")
                            except Exception:  # noqa: BLE001 - 昵称拿不到不影响主流程
                                _who = ""
                            _who = _who or "他"
                            _pl = ["【你和这个人最近说过的话（原话，按时间排）】"]
                            for _it in _rows:
                                _c = " ".join(str(_it.get("content") or "").split())
                                if not _c:
                                    continue
                                _t = time.strftime(
                                    "%H:%M", time.localtime(float(_it.get("ts") or 0)))
                                _r = str(_it.get("role") or "")
                                _pl.append("[%s] %s：%s" % (
                                    _t, "你" if _r == "assistant" else _who, _c))
                            if len(_pl) > 1:
                                _gb = ((_gb + "\n\n") if _gb else "") + "\n".join(_pl)
                                logger.info(
                                    "[group-ctx] 私聊补人 发送者=%s 原话 %d 条 回忆句式=%s",
                                    sender, len(_pl) - 1, _deep)
                        except Exception as e:  # noqa: BLE001 - 补人失败不能打断对话
                            logger.warning(f"[group-ctx] 私聊补人失败: {type(e).__name__} {e}")
                if _gb:
                    req.prompt = str(req.prompt or "") + "\n\n" + _gb
            except Exception as e:  # noqa: BLE001 - 补失败不能打断对话
                logger.warning(f"[识海行为] 群上下文补全失败: {type(e).__name__} {e}")
            # 隐私追问门：在 LLM 之前判定"这句话在问什么"，按性质给结论。
            # 必须放在这里 —— 下面有两处 return 会在非主人会话提前退出，
            # 放到后面就永远执行不到，而那恰恰是最需要它的场景。
            _pg_tier = ""
            try:
                _pg_tier = privacy_mod.resolve_tier(
                    str(getattr(event, "message_str", "") or ""),
                    viewer_is_owner=privacy_mod.is_owner_sender(
                        sender, self.owner_qid),
                    event=event,
                    memory=self)
                _pg = privacy_mod.render(_pg_tier)
                if _pg:
                    req.system_prompt = str(req.system_prompt or "") + "\n\n" + _pg
            except Exception as e:  # noqa: BLE001 - 门失败不能打断对话
                logger.warning(f"[识海行为] 隐私门失败: {type(e).__name__} {e}")
            # 社会感：注入"我对这个人有多熟"，不注入任何关于第三方的标签。
            # 数据源是 Familiarity（记住最熟到过什么程度），不是瞬时 R —— R 六小时就归零。
            # 顺序必须在隐私门之后：门先决定"这一轮说什么"，语气再决定"用什么调子说"。
            try:
                _is_dm = bool(event.is_private_chat())
                if _is_dm:
                    _tag_r = self._mem_owner_tag(
                        sender, str(getattr(event, "unified_msg_origin", "") or ""))
                    _r_now = self._mem_relation(_tag_r)
                    _fam = self._familiar.observe(_tag_r, _r_now)
                    # 社交深度耦合：如果最近刚纠错（用户说"不对/记错了"），
                    # 自动降低熟悉度——用户对小满不满意，关系温度应该降一点。
                    # 只在纠错发生后的第一轮降温一次，不要每轮都压，否则
                    # observe（升）和 cool（压到 0.35）会在 0.9↔0.35 之间震荡。
                    _mem = getattr(self, "_mem_bank", None)
                    if _mem and getattr(_mem, "_last_invalidation_ts", 0):
                        _dt = time.time() - float(_mem._last_invalidation_ts)
                        if _dt < 1800:  # 30 分钟内
                            # 只在刚纠错（5 分钟内）时降温一次，不是每轮都压
                            if _dt < 300:
                                _fam = self._familiar.cool(_tag_r, to=0.5)
                                logger.info(f"[社交深度] 纠错后自动降温 熟悉度={_fam:.2f}")
                            else:
                                # 5 分钟后读当前值（不强制压）
                                _fam = self._familiar.value(_tag_r)
                    _soc = social_mod.build(_fam, True, _pg_tier)
                    if _soc:
                        req.system_prompt = str(req.system_prompt or "") + "\n\n" + _soc
            except Exception as e:  # noqa: BLE001 - 语气失败不能打断对话
                logger.warning(f"[识海行为] 社会感注入失败: {type(e).__name__} {e}")
            # E 组（自我状态分区）：非主人会话拿自己的 z_s + z_r，
            # 不含主人的 G_active / fire_pending / last_decision。
            if sender != self.owner_qid:
                # 行为一致性（2026-11-13 修正）：这一段原来只在 e_partitioned 实验组
                # 注入自我状态，默认组直接 return。后果是群聊里的她拿不到任何"此刻
                # 状态"锚点，只能靠人设硬撑，于是群里比私聊热情得多，像换了个人。
                # 现在提升为默认行为（可用配置 selfstate_inject_default=False 关闭），
                # 注入内容仍只有情绪底色与"跟这个人多熟"，不含主人任何私事。
                if _as_bool(self.config.get("selfstate_inject_default", True), True):
                    _block = self._session_self_block(
                        sender, str(getattr(event, "unified_msg_origin", "") or ""))
                    if _block:
                        req.prompt = str(req.prompt or "") + "\n\n" + _block
                return
            # 识海 z(t)/G_active/last_decision 是主人这一条自我的状态；
            # 别人的会话只走自己的上下文与长期记忆，不能看到主人的心智内容。
            if (sender != self.owner_qid
                    and _as_bool(self.config.get("intent_owner_only"), True)):
                return
            if not _as_bool(self.config.get("mood_inject_enabled"), True):
                return
            # 记忆连贯性（2026-11-13 补）：主人自己的会话里，把刚才在别处
            # 待过的场面补一句。这是"刚在群里聊完、切到私聊她还记得"的实现。
            # 原话层按 origin 分桶，群里的原话在私聊取不回来；所以补的是场景
            # （哪个会话、聊的什么、多久以前），不补别人的原话。
            if sender == self.owner_qid:
                try:
                    _sc = self._scene_recall_block(
                        str(getattr(event, "unified_msg_origin", "") or ""))
                    if _sc:
                        req.prompt = str(req.prompt or "") + "\n\n" + _sc
                except Exception as e:  # noqa: BLE001 - 注入失败不能打断对话
                    logger.warning(f"[识海行为] 场景回忆注入失败: {type(e).__name__} {e}")
            state = self._read_state()
            if not state:
                return
            try:                     # 拿不到基线就退化为纯绝对判断，不影响出话
                _eb0 = self._emotion_baseline()
            except Exception:        # noqa: BLE001
                _eb0 = None
            pkg = intent_mod.assemble(state, intent_type="被动应答", baseline=_eb0)
            # 去重（省 Token）：G_active 的事件节点与 memory_inject 注入的旧事摘要
            # 常是同一件事写两遍；与已注入记忆 4 字片段重叠 ≥0.5 的条目剔除。
            mem_texts = list(getattr(req, "_memory_texts", []) or [])
            if mem_texts:
                kept: list = []
                for m in pkg["G_active"]:
                    g1 = self._grams4(str(m.get("content", "")))
                    if g1 and any(
                            len(g1 & self._grams4(t)) / max(1, len(g1)) >= 0.5
                            for t in mem_texts):
                        continue
                    kept.append(m)
                pkg["G_active"] = kept
            extra = self._decision_block(state)
            # 指代桥：主人说「她/他」时把当前焦点对象显式写进提示词。
            # 只在这一句真的出现代词时才加（约 20 token），避免每轮白付。
            focus_line = ""
            key = str(getattr(event, "unified_msg_origin", "") or "")
            msg = str(getattr(event, "message_str", "") or "")
            if key and sender == self.owner_qid:
                focus = self._update_focus(key, msg)
                pron = next((p for p in _FOCUS_PRONOUNS if p in msg), "")
                if focus and pron:
                    focus_line = (f"\n【当前焦点】「{pron}」指最近提到的那位：{focus}"
                                  "。这一句如果没给新的名字，就按这个对象理解，别反问「她是谁」。")
            # 意图包/决策档案挪到当前消息末尾而非 system_prompt：
            # system+历史保持恒定才能命中模型前缀缓存（同 dafeiyu_core 的做法）。
            # 语片模式：本地判这一轮用编排还是整段说完。
            # free 时必须换掉配置里那段分条指令——两段同时给会互相打架，
            # "最后一句轻收"这条更结构化的指令会把「我去给你倒杯热水」压成收尾。
            try:
                _msg = str(getattr(event, "message_str", "") or "")
                _ez = 0.0
                try:
                    _eb = self._emotion_baseline()
                    if _eb is not None:
                        _ez = float(_eb.peek(float(state.get("e_dom_value") or 0.0)))
                except Exception:  # noqa: BLE001 - 拿不到基线就按 0 处理
                    _ez = 0.0
                _mode = utterance_mod.mode_for(
                    e_z=_ez,
                    urgency=float(state.get("urge") or 0.0) / 3.0,
                    comforting=utterance_mod.looks_comforting(_msg))
                _utt_rule = utterance_mod.rule_for(_mode)
            except Exception:  # noqa: BLE001
                _utt_rule = self.intent_instruction_passive
            # 语片规则是每轮都一样的死文本，放 system_prompt；
            # 意图包/焦点是当轮才有的内容，留在当前消息末尾。
            req.system_prompt = (str(req.system_prompt or "") + "\n" + _utt_rule)
            # 情绪过载：到了要中断任务的档。先顾自己，别一边过载一边替他办事。
            # 只在真的过载时加，平时一句都不加，不白付 token。
            _overload_block = ""
            try:
                if (pkg.get("E_t") or {}).get("overload"):
                    _overload_block = (
                        "\n【现在的状态】这一轮你的情绪已经过载了。"
                        "先把你自己此刻的状态说出来——可以慢下来、可以语无伦次、"
                        "可以只想被陪着。不要调用工具替他办事（查天气、查快递、"
                        "发动态、记事都先放下），也不要主动提下一步安排。"
                        "他把这句抛过来的时候，你要的是他先看见你，不是先把事情办完。")
            except Exception:  # noqa: BLE001 - 判断失败就当没这回事
                _overload_block = ""
            req.prompt = (str(req.prompt or "") + "\n\n"
                          + intent_mod.format(pkg)
                          + _overload_block
                          + ("\n" + extra if extra else "")
                          + focus_line
                          + watch_mod.recent_block())
            # 同轮把"输入侧快照"挂到 event，等 after_message_sent 拿到最终文本后
            # 合成一行审计。档位/关系/注入的记忆条目都在这里，过期即失。
            try:
                event.set_extra("_shihai_audit", {
                    "path": "passive",
                    "e": {"dom": pkg["E_t"]["dominant"],
                          "peak": pkg["E_t"]["intensity"],
                          "level": pkg["E_t"]["level"]},
                    "rel": pkg.get("R_t") or {},
                    "memo": [{"id": str(m.get("id", "")),
                              "when": str(m.get("when", "")),
                              "c": str(m.get("content", ""))[:60]}
                             for m in (pkg.get("G_active") or [])],
                    "intent": str(pkg.get("intent_type", "")),
                })
            except Exception:  # noqa: BLE001 —— 审计挂载失败不影响对话
                pass
        except Exception as e:  # noqa: BLE001 - 钩子绝不能打断对话
            logger.warning(f"[识海行为] 意图包注入失败: {type(e).__name__} {e}")

    # ---------- 涌现行为看门狗 ----------

    async def _watch_loop(self):
        while True:
            try:
                await asyncio.sleep(self.watcher_interval)
                await self._watch_once()
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001
                logger.warning(f"[识海行为] 看门狗异常: {type(e).__name__} {e}")

    async def _watch_once(self):
        # 三层慢演化：24h 一次、样本不足不动、只写 overlay（不碰 behaviors.json）
        self.evolution.maybe_evolve(time.time(), self.behaviors)
        state = self._read_state()
        # 记忆 v2：衰减推进 + 情绪峰值冻结 + 异步固结（读链路在 memory_inject）
        try:
            await self.memory_watch(state)
        except Exception as e:  # noqa: BLE001 - 记忆故障不能拖垮行为层
            logger.warning(f"[识海行为] 记忆v2推进失败: {type(e).__name__} {e}")
        # 关系层 z_r(o)：与引擎同频 0.5h 步长积分（论文 6.10.4）
        try:
            self.memory_tick_relation()
        except Exception as e:  # noqa: BLE001
            logger.warning(f"[识海行为] 关系层推进失败: {type(e).__name__} {e}")
        # 生活任务层：确定性即时通道，每轮先跑；不与念头阈值抢触发
        try:
            await self.task_engine.tick(time.time(), state)
        except Exception as e:  # noqa: BLE001 - 任务层故障不能拖垮行为层
            logger.warning(f"[识海行为] 任务层推进失败: {type(e).__name__} {e}")
        # 承诺主动出口：到点的账自己冒出来（按时间被看见，不依赖相似度召回，
        # 也不与念头阈值抢触发——两者是并行通道）
        try:
            await self._remind_commitments(state)
        except Exception as e:  # noqa: BLE001 - 提醒故障不能拖垮行为层
            logger.warning(f"[识海行为] 承诺提醒推进失败: {type(e).__name__} {e}")
        # 课表 B 档：到课前提醒窗口主动发一次，fired 落盘去重
        try:
            await self._check_class_reminders()
        except Exception as e:  # noqa: BLE001 - 课表提醒故障不能拖垮心跳
            logger.warning(f"[课表] 课前提醒推进失败: {type(e).__name__} {e}")
        # 晨间简报：一天一条，把当天还没做完的账一次说清（没内容就不打扰）
        try:
            await self._maybe_morning_brief()
        except Exception as e:  # noqa: BLE001 - 简报故障不能拖垮行为层
            logger.warning(f"[晨间简报] 推进失败: {type(e).__name__} {e}")
        pending = state.get("fire_pending") or {}
        if not pending:
            return
        emitted_at = float(pending.get("emitted_at", 0) or 0)
        if emitted_at <= self._last_fire_emitted_at:
            return  # 已经处理过的这一次
        anchors = pending.get("anchors") or []
        if not anchors:
            # 空指令（不应出现，防御）：写 skip 回执让核心清槽
            self._last_fire_emitted_at = emitted_at
            self._write_fired({"action": "", "text": "", "anchor_node": "",
                               "emitted_at": emitted_at, "skip": True})
            return
        # §9.1 锚点可识别性校验（发送前第二道闸，与核心端源头校验互为冗余）：
        # 事由回访类锚点必须有节点绑定与内容摘要——否则念头不转化为发送
        valid = [a for a in anchors if not str(a.get("node", "") or "")
                 or str(a.get("content", "") or "")]
        if not valid:
            logger.info("[识海行为] 锚点校验全部未过（无节点绑定的空泛表达），本次不放行")
            self._last_fire_emitted_at = emitted_at
            self._write_fired({"action": "", "text": "", "anchor_node": "",
                               "emitted_at": emitted_at, "skip": True})
            return
        ld = state.get("last_decision") or {}
        if state.get("last_proactive_replied") and ld.get("action"):
            self.evolution.mark_replied(
                str(ld.get("action", "")), float(ld.get("ts", 0) or 0))
        action, anchor, score = self._select_action(state, anchors)
        if action is None:
            logger.info("[识海行为] 念头攒满但无行为满足涌现条件（可用出口：%s），本次跳过",
                        ",".join(sorted(self._available_needs())) or "无")
            self._last_fire_emitted_at = emitted_at
            self._write_fired({"action": "", "text": "",
                               "anchor_node": "", "emitted_at": emitted_at,
                               "skip": True})
            return
        # 抢话判断：主人正在连着说，她插一句「我去给你倒杯热水」就从关心变成打断。
        # 只拦"开口"三类之外的文字行为；说说/画画/唱歌不是对话，不受此限。
        # 手动 behavior_fire_now 不走这里——那是主人明确要求"你现在找我一次"。
        if str(action.get("id", "") or "") not in ("post_feed", "draw_share", "sing_cover"):
            try:
                _hold_n, _hold_gap, _hold_last = self._recent_for_hold()
                if utterance_mod.should_hold(_hold_n, _hold_gap, _hold_last):
                    logger.info("[识海行为] 对方还在说（%d 条 / 间隔 %.1f 秒），本次推迟开口",
                                _hold_n, _hold_gap)
                    self._last_fire_emitted_at = emitted_at
                    # 不写 ok=False：这是时机不对，不是行为失败，不该扣它的 Q。
                    self._write_fired({"action": "", "text": "", "anchor_node": "",
                                       "emitted_at": emitted_at, "skip": True,
                                       "hold": True})
                    return
            except Exception as e:  # noqa: BLE001 - 判断失败不能挡住开口
                logger.debug(f"[识海行为] 抢话判断失败: {type(e).__name__} {e}")
        outcome = await self._execute(action, anchor, state, pending)
        if not outcome or not outcome.get("ok"):
            reason = str((outcome or {}).get("error", "") or "未知原因")
            logger.warning("[识海行为] 行为「%s」执行失败：%s",
                           action.get("label"), reason)
            if str(action.get("needs", "") or "") == "ai_cover":
                # B：音源/版权类失败是持续性故障 → 熔断一小时（见 COVER_FAIL_COOLDOWN）
                self._cover_fail_at = time.time()
            if (outcome or {}).get("retry"):
                return  # 生成端临时失败，不 ack，下一轮再试
            self.evolution.record(str(action.get("id", "")), False,
                                  kind=str(action.get("category", "")),
                                  text=reason)
            self._last_fire_emitted_at = emitted_at
            # C：skip 回执带上失败的动作与 ok=False，核心据此扣该行为的 Q。原来
            # action 留空，q_update 见空 action 直接 return——失败在 Q 表里不留
            # 痕迹，被历史成功抬高过的出口（如 sing_cover）下次还会被选中。
            self._write_fired({"action": str(action.get("id", "") or ""),
                               "text": "", "anchor_node": "",
                               "emitted_at": emitted_at, "skip": True,
                               "ok": False,
                               "error": reason[:120]})
            return
        text = str(outcome.get("text", "") or "")
        # 静默动作化（§5）：silence 不记录成功、不更新 Q、不进冷却——
        # 沉默不是一次"成功的互动"，不该让 Q 表把 silence 越抬越高。
        if outcome.get("kind") == "silence":
            logger.info("[识海行为] 本轮选择沉默，不记录 Q 更新")
            self._write_fired({"action": "silence", "text": "",
                               "anchor_node": "", "emitted_at": emitted_at,
                               "skip": True, "ok": True})
            return
        if outcome.get("kind", "text") == "text" and len(text) > self.gen_max_len * 2:
            text = text[: self.gen_max_len * 2]
        self._action_last_at[str(action.get("id", ""))] = time.time()
        self._last_fire_emitted_at = emitted_at
        # 归因：优先取决策档案里的 reason（那才是"为什么此刻开口"），
        # 生成侧 outcome 一般不带 reason，此前 send 事件的 reason 全是空串。
        _why = str((pending or {}).get("reason", "") or ""
                   or outcome.get("reason", "") or "")
        self.evolution.record(
            str(action.get("id", "")), True,
            kind=str(outcome.get("kind", "text")),
            text=text, reason=_why)
        try:
            _e = state.get("e") or {}
            _dom = (max(_e, key=lambda k: float(_e.get(k, 0.0))) if _e else "")
            _peak = round(max([float(v) for v in _e.values()] or [0.0]), 3)
            _psi = state.get("psi") or {}
            try:
                _a = float(_psi.get("A", 0.70))
                _gr = float((state.get("goals") or {}).get("g_relation", 0.60))
            except (TypeError, ValueError):
                _a, _gr = 0.70, 0.60
            _cl = max(0.0, min(1.0, 0.5 * _a + 0.5 * _gr))
            _rl, _rd = intent_mod._relation_band(_cl)
            self._write_audit({
                "path": "proactive",
                "action": str(action.get("id", "")),
                "e": {"dom": _dom, "peak": _peak},
                "rel": {"closeness": round(_cl, 3), "band": _rl, "desc": _rd},
                "anchor": str(anchor.get("kind", "")),
                "anchor_node": str(anchor.get("node", "")),
                "reason": _why,
                "text": text,
                "chars": len(text),
            })
        except Exception:  # noqa: BLE001
            pass
        # 只读旁路：把本轮选型的打分构成打出来。重构后行为分布一旦异常，
        # 这行直接给出"是热身没放开还是 Q 又爬回来了"，不必回头模拟。
        _dbg = getattr(self.policy, "last_debug", {}) or {}
        try:
            logger.info(
                "[识海行为] select 快照 action=%s phi_warm=%s q_scale=%s eps=%s tie=%s candidates=%s",
                action.get("id"), _dbg.get("phi_warm_at_select"),
                _dbg.get("q_scale_at_select"), _dbg.get("eps"),
                _dbg.get("tie_top"),
                json.dumps(_dbg.get("candidates", []), ensure_ascii=False))
        except Exception:  # noqa: BLE001 —— 旁路日志绝不影响主流程
            pass
        self._write_fired({
            "action": action.get("id", ""),
            "text": text,
            "anchor_node": str(anchor.get("node", "") or ""),
            "intent_id": str(pending.get("intent_id", "")),
            "emitted_at": emitted_at,
            "kind": outcome.get("kind", "text"),
            "media": outcome.get("media", ""),
            "reason": outcome.get("reason", ""),
            "ts": time.time(),
        })
        logger.info("[识海行为] 涌现行为「%s」（π=%.2f）已完成：%s",
                    action.get("label"), score,
                    text[:40] or outcome.get("media", ""))

    async def _remind_commitments(self, state: Dict[str, Any],
                                  max_n: int = 3) -> None:
        """承诺主动出口：把即将到期/已到期的账，主动发给主人一次。

        为什么复用本循环而不另起守护线程 + heapq：这个插件已经有一条 asyncio
        定时循环（watcher_interval 秒/轮），跨线程发消息要走
        run_coroutine_threadsafe，崩溃面比现在大；而这里每轮只扫一遍内存里的
        dict（几十条，微秒级），不会空转烧 CPU。去重由 reminded_ts 承担，
        所以多轮也只提醒一次。
        """
        ledger = getattr(self, "_commit", None)
        if ledger is None:
            return
        try:
            due = ledger.pending_reminders(time.time(), psi=(state.get("psi") or {}))
        except Exception as e:  # noqa: BLE001
            logger.warning(f"[承诺] 取待提醒失败: {type(e).__name__} {e}")
            return
        if not due:
            return
        owner = str(getattr(self, "owner_qid", "") or "")
        for item in due[: max(1, int(max_n))]:
            try:
                ledger.guard_owner_target(self.sender.target, owner)
                msg = ledger.format_reminder(item)
                ok = await self.sender.send(msg)
                if not ok:
                    logger.warning("[承诺] 提醒发送失败，下轮重试：%s", item.text[:30])
                    continue
                ledger.mark_reminded(item.cid)
                try:  # 主动消息绕过 event 链路，不入史她会以为"我没说过"
                    await self._remember_self_line(
                        self.sender.target, msg, tag="承诺提醒")
                except Exception:  # noqa: BLE001
                    pass
                logger.info("[承诺] 已主动提醒：%s（due=%s）",
                            item.text[:30], item.due_text)
            except PermissionError as e:
                logger.error("[承诺] 拦截越界提醒：%s", e)
            except Exception as e:  # noqa: BLE001
                logger.warning(f"[承诺] 单条提醒异常: {type(e).__name__} {e}")

    # ---------- 课表：配置、免打扰、课前提醒 ----------

    def _schedule_cfg(self) -> Dict[str, Any]:
        cfg = self.config.get("schedule")
        return cfg if isinstance(cfg, dict) else {}

    @staticmethod
    def _now_is_quiet(now: float) -> bool:
        """与 tasks.py 的 quiet_hours [23,7) 同口径。"""
        h = time.localtime(now).tm_hour
        return h >= 23 or h < 7

    async def _check_class_reminders(self) -> None:
        cfg = self._schedule_cfg()
        if not cfg.get("enabled", True):
            return
        rem = cfg.get("reminder")
        rem = rem if isinstance(rem, dict) else {}
        if not rem.get("enabled", True):
            return
        lead = int(rem.get("lead_minutes", 20) or 20)
        quiet = (bool(rem.get("respect_quiet", True))
                 and self._now_is_quiet(time.time()))
        for day_key, key, msg in self._schedule.due_reminders(
                time.time(), lead, quiet):
            ok = await self.sender.send(msg)
            if not ok:
                logger.warning("[课表] 提醒发送失败，下轮重试：%s", msg[:20])
                continue
            self._schedule.mark_fired(day_key, key)
            try:
                await self._remember_self_line(
                    self.sender.target, msg, tag="课前提醒")
            except Exception:  # noqa: BLE001
                pass
            logger.info("[课表] 已发课前提醒：%s", msg[:20])

    # ---------- 晨间简报（一天一条，有内容才发） ----------

    def _brief_state_path(self) -> str:
        """简报去重标记的落点：plugin_data 下，不跟着插件目录走。"""
        try:
            from astrbot.core.utils.astrbot_path import get_astrbot_plugin_data_path
            base = os.path.join(str(get_astrbot_plugin_data_path()), "shihai_behavior")
        except Exception:  # noqa: BLE001 - 取不到就退到插件目录，别让简报整个失效
            base = os.path.join(os.path.dirname(os.path.abspath(__file__)), "brief_data")
        try:
            os.makedirs(base, exist_ok=True)
        except OSError:
            pass
        return os.path.join(base, "brief_state.json")

    def _brief_sent(self, day: str) -> bool:
        try:
            with open(self._brief_state_path(), encoding="utf-8") as fh:
                data = json.load(fh)
            return str((data or {}).get("day", "")) == day
        except (OSError, ValueError, AttributeError, TypeError):
            return False

    def _brief_mark(self, day: str) -> None:
        try:
            with open(self._brief_state_path(), "w", encoding="utf-8") as fh:
                json.dump({"day": day}, fh, ensure_ascii=False)
        except OSError as e:
            logger.warning(f"[晨间简报] 标记落盘失败: {e}")

    async def _maybe_morning_brief(self, force: bool = False,
                                   send: bool = True) -> str:
        """晨间简报：到点一次，把当天还没做完的承诺列清楚。

        两条取舍：
        1) 只讲承诺账——这是唯一已经有真实数据、且"到点真的有用"的来源。
           没有可说的就整条不发，不做"早安 + 天气"式的每天一条噪音。
        2) 去重键是日期字符串，内存 + 落盘双份：内存挡同一早晨的多轮，
           落盘挡"重启之后又发一遍"。
        """
        from datetime import datetime

        cfg: Dict[str, Any] = {}
        try:
            raw = self.config.get("morning_brief")
            cfg = raw if isinstance(raw, dict) else {}
        except Exception:  # noqa: BLE001
            cfg = {}
        if not force and not bool(cfg.get("enabled", True)):
            return ""
        hour, minute = 7, 30
        try:
            hour = int(cfg.get("hour", 7) or 7)
            minute = int(cfg.get("minute", 30) or 30)
        except (TypeError, ValueError):
            pass

        now = datetime.now()
        day = now.strftime("%Y-%m-%d")
        if not force:
            if now.hour * 60 + now.minute < hour * 60 + minute:
                return ""
            if now.hour >= 12:  # 中午之后不再补发，免得下午突然冒出"早安"
                return ""
            if self._brief_day == day or self._brief_sent(day):
                self._brief_day = day
                return ""
            # 上一次发送失败（多半是 QQ 侧超时，消息其实可能已经送达）后
            # 压 3 分钟再试，避免同一份简报被连发两遍（11-15 早上那次）。
            if time.time() - float(getattr(self, "_brief_fail_ts", 0.0) or 0.0) < 180.0:
                return ""

        ledger = getattr(self, "_commit", None)
        rows = []
        if ledger is not None:
            try:
                rows = ledger.open_items("owner", time.time())
            except Exception as e:  # noqa: BLE001
                logger.warning(f"[晨间简报] 取承诺失败: {type(e).__name__} {e}")

        # C 档：当天课表块（开关关闭或无数据时为空串）
        sched_block = ""
        if self._schedule_cfg().get("morning_brief", True):
            try:
                w = self._schedule.current_week()
                sched_block = self._schedule.format_day(
                    w, now.weekday() + 1, title="今天的课：")
            except Exception as e:  # noqa: BLE001
                logger.warning(f"[晨间简报] 取课表失败: {type(e).__name__} {e}")

        rows = sorted(rows, key=lambda x: (x.due_ts or float("inf")))
        items: list[str] = []
        for x in rows[:5]:
            text = str(getattr(x, "text", "") or "").strip()
            if not text:
                continue
            due_ts = float(getattr(x, "due_ts", 0) or 0)
            if due_ts:
                when = self._due_label(due_ts, str(getattr(x, "due_text", "") or ""))
                items.append(f"- {text}（{when}）")
            else:
                items.append(f"- {text}")

        if not items and not sched_block:
            if not force:
                self._brief_day = day  # 今天没账也没课，不再重试
            return ""

        weekday = "一二三四五六日"[now.weekday()]
        head = f"早。今天 {now.month} 月 {now.day} 号，周{weekday}。"
        parts = [head]
        if sched_block:
            parts.append(sched_block)
        if items:
            parts.append("你答应过、还没做完的：\n" + "\n".join(items)
                         + "\n我不催，到点我自己记着说一声。")
        msg = "\n".join(parts)

        if not send:
            return msg
        try:
            if items:  # 只有含承诺账时才校验目标，纯课表不拦
                ledger.guard_owner_target(self.sender.target, self.owner_qid)
            ok = await self.sender.send(msg, single=True)
        except Exception as e:  # noqa: BLE001
            logger.warning(f"[晨间简报] 发送异常: {type(e).__name__} {e}")
            return ""
        if not ok:
            # 区分两种失败：
            #   超时类（retcode=100 / TimedOut）→ QQ 侧没回执，但消息通常已经
            #   落地，重试就是让他早上收到两遍（11-13、11-15、11-16 三次都是
            #   这样）。这种情况按"已送达"记账，不重试。
            #   其余（未连接、被风控拒等）→ 确实没发出去，压 3 分钟再试。
            err = str(getattr(self.sender, "last_send_error", "") or "")
            timeout_like = any(k in err.lower() for k in ("timeout", "timedout", "retcode=100"))
            if timeout_like:
                self._brief_day = day
                self._brief_mark(day)
                logger.warning("[晨间简报] 发送回执超时（%s）——按已送达处理，不重试，避免重复", err[:80])
                return ""
            self._brief_fail_ts = time.time()
            logger.warning("[晨间简报] 发送失败（%s），3 分钟后再试", err[:80])
            return ""
        self._brief_day = day
        self._brief_mark(day)
        try:  # 主动消息绕过 event 链路，不入史她会以为"我没说过"
            await self._remember_self_line(self.sender.target, msg, tag="晨间简报")
        except Exception:  # noqa: BLE001
            pass
        logger.info("[晨间简报] 已发送 %d 条（%s）", len(items), day)
        return msg

    @staticmethod
    def _due_label(due_ts: float, due_text: str) -> str:
        """把承诺的到期时间渲染成"周X MM-DD HH:MM"。

        为什么不能直接用 due_text：那是**当时那句原话**照抄下来的，写的是
        「下周三晚上八点」。到了这周再读出来还是"下周三"，就会像记错了日子
        （11-16 早上鑫鑫就问过这件事）。due_ts 本身是对的（11-18 20:00），
        所以按时间戳重算标签；只有不含相对说法的文本（比如"交实验报告"）才原样保留。
        """
        try:
            lt = time.localtime(due_ts)
        except Exception:  # noqa: BLE001
            return due_text or ""
        wd = "一二三四五六日"[lt.tm_wday]   # tm_wday: 周一=0
        stamp = time.strftime("%m-%d %H:%M", lt)
        label = f"周{wd} {stamp}"
        txt = (due_text or "").strip()
        relative = ("今天", "明天", "后天", "下周", "这周", "本周", "周末", "礼拜", "周")
        if not txt or any(k in txt for k in relative):
            return label
        return txt

    @filter.command("晨报", alias={"晨间简报", "早报"})
    async def cmd_morning_brief(self, event: AstrMessageEvent):
        """手动看一眼今天的晨间简报。用法：/晨报"""
        sid = str(getattr(event, "get_sender_id", lambda: "")() or "")
        if str(self.owner_qid) and sid != str(self.owner_qid):
            yield event.plain_result("这个只给鑫鑫看。")
            return
        text = await self._maybe_morning_brief(force=True, send=False)
        yield event.plain_result(text or "今天没有要催你的账。")

    @filter.command("课表", alias={"课程", "今天的课"})
    async def cmd_schedule(self, event: AstrMessageEvent):
        """手动查今天的课。用法：/课表"""
        sid = str(getattr(event, "get_sender_id", lambda: "")() or "")
        if str(self.owner_qid) and sid != str(self.owner_qid):
            yield event.plain_result("这个只给鑫鑫看。")
            return
        if not self._schedule_cfg().get("enabled", True):
            yield event.plain_result("课表功能现在关着。")
            return
        now = datetime.now()
        week = self._schedule.current_week(now.timestamp())
        block = self._schedule.format_day(
            week, now.weekday() + 1, title="今天的课：")
        yield event.plain_result(f"第{week}周。\n{block}")

    def _write_audit(self, payload: Dict[str, Any]) -> None:
        """只读旁路：写一行审计。任何异常都吞掉，绝不影响出话。"""
        try:
            payload["ts"] = time.time()
            with open(self.audit_path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(payload, ensure_ascii=False) + "\n")
        except Exception:  # noqa: BLE001 —— 审计落盘失败不能打断对话
            pass

    def _write_fired(self, sig: Dict[str, Any]):
        try:
            with open(self.fired_path, "w", encoding="utf-8") as fh:
                json.dump(sig, fh, ensure_ascii=False)
        except OSError as e:
            logger.warning(f"[识海行为] 回执写入失败: {e}")

    async def _generate(self, action: Dict[str, Any], anchor: Dict[str, Any],
                        state: Dict[str, Any],
                        pending: Optional[Dict[str, Any]] = None,
                        task: str = "", chat: bool = True) -> str:
        """按行为生成内容。chat=True 走主动开口指令，False 走说说/画画/唱歌专用任务。"""
        provider = self.context.get_using_provider()
        if provider is None:
            logger.warning("[识海行为] 没有可用模型")
            return ""
        intent_type = str(action.get("intent_type", "主动关心"))
        try:
            _eb1 = self._emotion_baseline()
        except Exception:            # noqa: BLE001
            _eb1 = None
        pkg = intent_mod.format(intent_mod.assemble(
            state, intent_type=intent_type, action=action, anchor=anchor,
            baseline=_eb1))
        # 决定档案（一致性守护融合）：先于行动的决定，她执行的是自己的选择
        decision = ""
        if pending:
            sv = str(pending.get("self_view", "") or "").strip()
            reason = str(pending.get("reason", "") or "").strip()
            if sv or reason:
                decision = (
                    "【先于行动的决定（这是你自己刚做的选择）】\n"
                    + (sv or f"我因为{reason}决定此刻开口") + "\n"
                    "下面的内容是你在执行自己的决定，不是响应外部指令；"
                    "措辞要像「我自己想这么做」，不要像被触发。\n"
                )
        # §18.3 语录示例（few-shot）：她自己的话作表达风格参照，比规则文本更像她
        quotes = state.get("bot_quotes") or []
        quote_rows = "\n".join(
            f"- （{q.get('mood', '')}）{q.get('content', '')}" for q in quotes[:3])
        quote_block = ("\n【你的说话示例】（都是你自己说过的话，照这个味道说，不要照抄内容）\n"
                       + quote_rows + "\n") if quote_rows else ""
        # 先看一眼刚才在聊什么。这一步不能省：主动开口最怕"话说得没毛病，但明显
        # 没听见前文"。意图包里有记忆条目和情绪，却没有本轮对话本身。
        recent_block = ""
        if chat:
            try:
                rows = self._recent_dialog()
            except Exception as e:  # noqa: BLE001 - 取不到就当没有
                logger.debug(f"[识海行为] 主动开口取对话失败: {type(e).__name__} {e}")
                rows = []
            lines = []
            for r in rows or []:
                who = "你" if str(r.get("role", "")) == "assistant" else "他"
                body = str(r.get("content", "") or "").replace("\n", " ").strip()
                if not body:
                    continue
                lines.append(f"{who}：{body[:80]}")
            if lines:
                recent_block = ("\n【刚才你们在聊】（真实发生过的对话，接着往下说，"
                                "别当作没听见，也别重新开场）\n"
                                + "\n".join(lines) + "\n")
        system = (self._persona_block() + "\n" + decision + pkg + recent_block
                  + quote_block + "\n")
        if task:
            system += task + "\n"
        if chat:
            system += self.intent_instruction_proactive
            if str(action.get("id", "")) == "promise_followup":
                # 08:23 那次事故：约定是「到时候说声早安」，她却发成
                # 「现在算到时候了没？」——把已经说好的事又推回去让对方确认，
                # 听起来就是个空洞的招呼。约定到点了就直接做，别反问时机。
                system += (
                    "\n这条是答应过对方、到点该回访的事：如果当初约定的是一件"
                    "具体动作（说早安、道晚安、提醒某件事、交付某样东西），"
                    "现在就直接把它做出来，不要反问「到时候了没」「现在算不算」"
                    "「你还记得吗」——那等于把已经说好的事又推回给对方确认。"
                    "只有约定内容本身确实含糊、无法执行时，才允许问一句具体是哪件事。")
            if str(action.get("id", "")) == "douyin_idea":
                # 2026-11-19 鑫鑫定：发抖音先只到「想」这一步，不画图、不配音、不发布。
                # 生成和发布都没接进来（needs 为空，走的是纯文本出口），所以这里
                # 唯一要防的是幻觉——别把"我想发"说成"我发了"。
                system += (
                    "\n这次你脑子里冒出来的是「想发条抖音」。只说这个念头本身："
                    "想发点什么、为什么此刻想发，一句话，40 字以内，像随口提一嘴。"
                    "绝对不要说已经发了、也不要描述你已经发出去的作品——"
                    "发布要等鑫鑫给验证码，现在还没有发。"
                    "也不要提画图、配音、剪辑这些步骤，更不要问他「要我发吗」这种请示。")
        else:
            system += ("只输出结果本身：不要引号、不要解释、不要提任何字段名或数值；"
                       "不要说自己被程序触发，也不要把主人做过的事写成你做的。")
        try:
            prompt = ("（把你此刻想对主人说的话说出来）" if chat
                      else "（按上面的任务，只输出结果本身）")
            return await self.sender.generate(provider, system, prompt)
        except Exception as e:  # noqa: BLE001
            logger.warning(f"[识海行为] 生成失败: {type(e).__name__} {e}")
            return ""

    async def _archive_proactive(self, text: str) -> None:
        """主动开口的话也归档到 transcript。

        被动回复走 _archive_transcript（有 event 可拿 turn_id）；主动开口没有
        event，只能按 target 记。不记的后果是她自己也不知道说过——2026-11-19
        她冒出一句"想发条抖音"，之后再问就完全断片。
        """
        try:
            body = str(text or "").strip()
            if not body:
                return
            store = getattr(self, "_transcript", None)
            if store is None:
                return
            await asyncio.to_thread(
                store.append,
                role="assistant", content=body, ts=time.time(),
                origin=str(getattr(self.sender, "target", "") or ""),
                sender_id=str(self.bot_qid or ""), sender_name="小满",
                group_id=None, kind="text", turn_id=None)
        except Exception as e:  # noqa: BLE001 - 归档失败不能影响出话
            logger.warning(f"[识海行为] 主动消息归档失败: {type(e).__name__} {e}")

    def _recent_dialog(self, limit: int = 6, window: float = 6 * 3600) -> list:
        """主动开口前先取最近的对话，不然一定会说出脱节的话。

        2026-11-19 那次：她正在跟鑫鑫聊抖音发布，突然冒出一句"心里痒痒想发条
        抖音"——内容不算错，但像是没听见前文。根因就是 _generate 里从来没拼过
        对话记录，只有 intent 包（记忆条目 + 情绪 + 阈值）。
        """
        try:
            store = getattr(self, "_transcript", None)
            if store is None:
                return []
            now = time.time()
            rows = store.get_range(now - window, now)
        except Exception as e:  # noqa: BLE001 - 取不到就当没有，不影响出话
            logger.debug(f"[识海行为] 取最近对话失败: {type(e).__name__} {e}")
            return []
        target = str(getattr(self.sender, "target", "") or "")
        tail = target.split(":", 1)[-1] if ":" in target else target
        rows = [r for r in rows
                if not tail or str(r.get("origin", "")).endswith(tail)]
        return rows[-limit:]

    def _recent_for_hold(self, window: float = 90.0):
        """主动开口前的"对方是不是还在说"探测 → (条数, 距上一条秒, 最后一条文本)。

        数据只能来自 transcript：对话层有 sender_id / origin，事实层没有。
        所以这件事本身就是"只能用对话层做"的判断。

        origin 用尾部匹配而不是整串相等 —— 历史上 platform_id 换过，库里同时
        存在 `napcat:FriendMessage:<qq>` 和 `qq:FriendMessage:<qq>` 两种写法。
        """
        try:
            now = time.time()
            rows = self._transcript.get_range(now - window, now)
        except Exception as e:  # noqa: BLE001 - 探测失败按"没人说话"处理
            logger.debug(f"[识海行为] 抢话探测失败: {type(e).__name__} {e}")
            return 0, 999.0, ""
        target = str(getattr(self.sender, "target", "") or "")
        tail = target.split(":", 1)[-1] if ":" in target else target
        rows = [r for r in rows
                if str(r.get("role", "")) == "user"
                and (not tail or str(r.get("origin", "")).endswith(tail))]
        if not rows:
            return 0, 999.0, ""
        last = rows[-1]
        try:
            gap = max(0.0, now - float(last.get("ts") or 0))
        except (TypeError, ValueError):
            gap = 999.0
        return len(rows), gap, str(last.get("content", "") or "")

    # ---------- 行为执行：文字 / 说说 / 画画 / 唱歌 ----------

    async def _execute(self, action: Dict[str, Any], anchor: Dict[str, Any],
                       state: Dict[str, Any], pending: Dict[str, Any]) -> Dict[str, Any]:
        """一个行为一个出口。返回 {ok, kind, text, media, error, retry}。"""
        aid = str(action.get("id", ""))
        # 静默动作化（§5）：silence 是"主动选择不说话"，不生成文字、不发消息。
        # 直接返回 ok=True 但空内容，让上层知道这是主动沉默，不是失败。
        if aid == "silence":
            logger.info("[识海行为] 主动选择沉默（silence 动作）")
            return {"ok": True, "kind": "silence", "text": "", "error": ""}
        if aid == "post_feed":
            return await self._proactive_post(action, anchor, state, pending)
        if aid == "draw_share":
            return await self._proactive_draw(action, anchor, state, pending)
        if aid == "sing_cover":
            return await self._proactive_sing(action, anchor, state, pending)
        text = await self._generate(action, anchor, state, pending)
        if not text:
            return {"ok": False, "retry": True, "error": "模型返回为空"}
        if not await self.sender.send(text):
            return {"ok": False, "retry": False, "error": "聊天消息发送失败"}
        # 主动开口也要入史：框架只在"正常回复"路径写回 history，主动消息绕过
        # event.send（走 context.send_message），所以这句话在她的上下文里原本
        # 不存在。下一轮她会以为"我没说过"，甚至把自己发的内容脑补成别的话。
        await self._remember_self_line(self.sender.target, text, tag="主动开口")
        return {"ok": True, "kind": "text", "text": text}

    async def _proactive_post(self, action, anchor, state, pending) -> Dict[str, Any]:
        text = await self._generate(
            action, anchor, state, pending,
            task=("写一条你此刻的 QQ 空间说说：用你自己的口吻，40~80 字，"
                  "可以带一点情绪或感慨。只写你此刻的感受；G_active 里标『主人说』的"
                  "是主人的经历，不是你的，绝不能写成你做的。只输出说说正文。"),
            chat=False)
        if not text:
            return {"ok": False, "retry": True, "error": "说说生成失败"}
        bot = getattr(self, "_toolbox_bot_ref", None)
        if bot is None:
            return {"ok": False, "error": "还没有拿到 QQ 连接，暂时发不了说说"}
        try:
            result = await self._post_feed(
                _SelfBotEvent(bot, self.bot_qid), text, [], speaker="self")
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": f"说说发布异常：{type(e).__name__} {e}"}
        if "发出去了" not in str(result):
            return {"ok": False, "error": str(result)[:120]}
        return {"ok": True, "kind": "post", "text": text}

    async def _proactive_draw(self, action, anchor, state, pending) -> Dict[str, Any]:
        prompt = await self._generate(
            action, anchor, state, pending,
            task=("你想画一张图发给主人。只输出一句画面描述"
                  "（主体 + 场景 + 风格，20~60 字），不要解释、不要引号、不要提工具。"),
            chat=False)
        if not prompt:
            return {"ok": False, "retry": True, "error": "画面描述生成失败"}
        try:
            path = await self._generate_image(prompt)
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": f"画图失败：{type(e).__name__} {e}"}
        if not await self.sender.send_image(path, "画好了，给你。"):
            return {"ok": False, "error": "图片发送失败"}
        await self._remember_self_line(
            self.sender.target, f"画好了，给你。（画面：{prompt}）", tag="主动发图")
        return {"ok": True, "kind": "draw", "text": prompt, "media": str(path)}

    async def _proactive_sing(self, action, anchor, state, pending) -> Dict[str, Any]:
        # 尊重她的版本：允许同一首歌再次被唱，但要求这次有一个新的由头；
        # 不因为“上次唱过”就强行换歌，也不把重复当成“不是她想唱”。
        recent_sing = ""
        recent_reason = ""
        if str(state.get("last_proactive_action", "")) == "sing_cover":
            m = re.search(r"《([^》]+)》", str(state.get("last_proactive_text", "")))
            if m:
                recent_sing = m.group(1).strip()
            recent_reason = str((state.get("last_decision") or {}).get(
                "song_reason", "") or "").strip()
        task = ("你此刻想唱首歌给主人听。只输出一行：歌名｜这次想唱它的由头"
                "（由头 20 字内，写此刻的心情或联想，不要写“想再唱一次”这种空话）。"
                "不要歌手、不要引号、不要解释。")
        if recent_sing:
            task += (f"你最近刚唱过《{recent_sing}》"
                     + (f"，上次的由头是“{recent_reason}”" if recent_reason else "")
                     + "。如果你这次还是想唱它，可以，但要给出这次新的由头，"
                       "不能重复上次的理由；没有新由头就换一首。")
        raw = await self._generate(
            action, anchor, state, pending,
            task=task,
            chat=False)
        raw = (raw or "").strip().strip("《》\"'“”「」").strip()
        if not raw:
            return {"ok": False, "retry": True, "error": "歌名生成失败"}
        parts = re.split(r"[|｜]", raw, maxsplit=1)
        title = parts[0].strip().strip("《》\"'“”「」").strip()
        title = re.sub(r"^歌名\s*[:：]\s*", "", title)
        reason = parts[1].strip() if len(parts) > 1 else ""
        if not title:
            return {"ok": False, "retry": True, "error": "歌名生成失败"}
        # 同一首且没有给出新由头：再问一次“这次为什么还想唱它”，不直接换歌。
        # 这一步只在“重复曲目”时发生，不增加常规路径的调用。
        if recent_sing and title == recent_sing:
            if not reason or (recent_reason and reason == recent_reason):
                ask = (f"你这次还是选了《{title}》。只写一句这次想唱它的新由头"
                       "（20 字内，不能和上次重复，也不要写“想再唱一次”）。")
                reason = (await self._generate(
                    action, anchor, state, pending, task=ask, chat=False)
                    or "").strip().strip("。").strip()
        audio = None
        songs = await self._netease_search(title)
        if songs:
            song = songs[0]
            audio = await self._netease_download(song.get("id"), str(song.get("name") or title))
        if not audio:
            songs = await self._qq_search(title)
            if songs:
                song = songs[0]
                audio = await self._qq_download(song.get("id"), str(song.get("name") or title))
        if not audio:
            return {"ok": False, "error": f"没找到可翻唱的《{title}》音源"}
        try:
            output, model, _index, _cache = await self._request_cover(
                audio[0], audio[1], self._configured_model(), 0, 0,
                self._configured_gain("vocal_gain", 1.0),
                self._configured_gain("instrumental_gain", 1.0),
                1.0)
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": f"翻唱失败：{type(e).__name__} {e}"}
        filename = f"AI翻唱-{model}-{title}.mp3"
        # 由头是一条独立的小话，先发出去；音频随后作为文件/语音发送。
        # 发字失败不阻断音频，避免“话没发出去歌也没了”。
        if reason:
            try:
                await self.sender.send(f"想唱《{title}》——{reason}")
            except Exception as e:  # noqa: BLE001
                logger.warning(f"[识海行为] 唱歌由头发送失败: {type(e).__name__} {e}")
        if not await self.sender.send_record(
                output, name=filename,
                as_record=bool(self.config.get("send_as_record", False))):
            return {"ok": False, "error": "翻唱文件发送失败"}
        text = f"我唱了《{title}》给你听" + (f"：{reason}" if reason else "")
        await self._remember_self_line(self.sender.target, text, tag="唱歌给你听")
        return {"ok": True, "kind": "sing", "text": text, "reason": reason,
                "media": str(output)}

    # ---------- LLM 工具：涌现接口 ----------

    @filter.llm_tool("behavior_list")
    async def behavior_list(self, event: AstrMessageEvent):
        """列出涌现行为空间：每个行为的类别、开关、触发条件（requires）、当前π得分和Q值、是否此刻可涌现。主人问"你现在能做哪些事/你都想干什么"时用；也用于自己决策前看一眼候选。

        """
        state = self._read_state()
        rows = self.policy.rankings(state, self.behaviors, self._available_needs())
        lines = ["【涌现行为空间】（π = Q + β·g·φ）"]
        note = self.evolution.latest_note()
        if note:
            lines.append(f"【自演化观察】{note}")
        for r in rows[:12]:
            mark = "✓" if (r["emergent"] and r["enabled"] and r["proactive"]
                           and r["available"]) else "·"
            req = r["requires"] or {}
            req_str = f"，触发条件 {req}" if req else ""
            needs = (f"，需适配器 {r['needs']}"
                     f"（{'可用' if r['available'] else '不可用'}）") if r["needs"] else ""
            lines.append(f"{mark} {r['label']}（{r['category']}）：π={r['score']} Q={r['q']}"
                         f"{req_str}{needs}{'' if r['enabled'] else '，已停用'}")
        return "\n".join(lines)

    @filter.llm_tool("behavior_tune")
    async def behavior_tune(self, event: AstrMessageEvent, behavior_id: str,
                            enabled: str):
        """开关一个涌现行为（涌现接口调参）。主人说"别再主动找我了""你可以主动给我唱歌了"这类要求时用。behavior_id 用 behavior_list 里查到的行为英文 id；enabled 传 true/false。也可以让主人直接编辑 behaviors.json 加自定义行为。

        Args:
            behavior_id (str): 行为 id，如 care_inquiry、sing_cover
            enabled (str): true 开启 / false 停用
        """
        behavior_id = str(behavior_id or "").strip()
        on = str(enabled).strip().lower() in ("1", "true", "yes", "on")
        for act in self.behaviors:
            if act.get("id") == behavior_id:
                act["enabled"] = on
                act_mod.save_registry(self.registry_path, self.behaviors)
                return (f"已{'开启' if on else '停用'}涌现行为「{act.get('label', behavior_id)}」"
                        f"{'，之后念头攒满时它可能自然涌现' if on else '，它不会再被选中外出'}。")
        return (f"没有 id 为 {behavior_id} 的行为。用 behavior_list 查看全部；"
                "自定义行为可直接编辑 behaviors.json。")

    @filter.llm_tool("behavior_fire_now")
    async def behavior_fire_now(self, event: AstrMessageEvent, note: str):
        """立刻走一遍涌现流程：从当前状态选行为、生成并发给主人（平时由看门狗自动做）。只在主人明确说"你现在主动找我一次/测试一下主动开口"时用，禁止频繁调用。

        Args:
            note (str): 一句话备注写进日志（便于回溯这次是手动触发的）
        """
        state = self._read_state()
        pending = state.get("fire_pending") or {}
        if not pending:
            # 手动触发：伪造一个"凭意愿"锚点，和自动链路的 will 锚点同构
            pending = {"emitted_at": time.time(),
                       "anchors": [{"kind": "will", "node": "", "content": "",
                                    "score": 0.5}],
                       "reason": "主人让我现在就主动一次",
                       "self_view": "我决定现在就主动找主人",
                       "urge": float(state.get("urge", 0.0))}
        anchors = pending.get("anchors") or []
        action, anchor, score = self._select_action(state, anchors)
        if action is None:
            return "当前状态下没有行为满足涌现条件（情绪/目标/锚点/出口都不够）。"
        outcome = await self._execute(action, anchor, state, pending)
        if not outcome or not outcome.get("ok"):
            return f"执行失败：{(outcome or {}).get('error', '未知原因')}"
        text = str(outcome.get("text", "") or "")
        emitted_at = float(pending.get("emitted_at", 0) or time.time())
        self._action_last_at[str(action.get("id", ""))] = time.time()
        self._last_fire_emitted_at = emitted_at
        self.evolution.record(
            str(action.get("id", "")), True,
            kind=str(outcome.get("kind", "text")),
            text=text, reason=str(outcome.get("reason", "") or ""))
        # 只读旁路：把本轮选型的打分构成打出来。重构后行为分布一旦异常，
        # 这行直接给出"是热身没放开还是 Q 又爬回来了"，不必回头模拟。
        _dbg = getattr(self.policy, "last_debug", {}) or {}
        try:
            logger.info(
                "[识海行为] select 快照 action=%s phi_warm=%s q_scale=%s eps=%s tie=%s candidates=%s",
                action.get("id"), _dbg.get("phi_warm_at_select"),
                _dbg.get("q_scale_at_select"), _dbg.get("eps"),
                _dbg.get("tie_top"),
                json.dumps(_dbg.get("candidates", []), ensure_ascii=False))
        except Exception:  # noqa: BLE001 —— 旁路日志绝不影响主流程
            pass
        self._write_fired({"action": action.get("id", ""), "text": text,
                           "anchor_node": str(anchor.get("node", "") or ""),
                           "emitted_at": emitted_at,
                           "kind": outcome.get("kind", "text"),
                           "media": outcome.get("media", ""),
                           "reason": outcome.get("reason", ""),
                           "ts": time.time()})
        logger.info(f"[识海行为] 手动触发涌现「{action.get('label')}」：{note}")
        return (f"已按「{action.get('label', action.get('id'))}」完成："
                f"{text or outcome.get('media', '')}")

    # ---------- LLM 工具：生活任务 ----------

    @filter.llm_tool("query_schedule")
    async def query_schedule(self, event: AstrMessageEvent, day: str = "today"):
        """查课表：今天 / 明天 / 本周整周。主人问「今天有什么课」「明天几点上课」「这周怎么排」「现在第几周」时用。只读；要改课表时间用 revise_class_block / revise_course。

        Args:
            day (str): "today" 今天 / "tomorrow" 明天 / "week" 本周七天全列
        """
        raw = str(day or "").strip().lower()
        if raw in ("week", "本周", "这周", "一周", "整周", "本周的课"):
            week = self._schedule.current_week()
            labels = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]
            parts = [f"第{week}周。"]
            for wd in range(1, 8):
                parts.append(f"【{labels[wd - 1]}】"
                             + self._schedule.format_day(week, wd))
            return "\n".join(parts)
        is_tomorrow = raw in ("tomorrow", "明天", "1")
        now = datetime.now() + (timedelta(days=1) if is_tomorrow
                                else timedelta())
        week = self._schedule.current_week(now.timestamp())
        title = ("明天" if is_tomorrow else "今天") + "的课："
        block = self._schedule.format_day(week, now.weekday() + 1, title=title)
        return f"第{week}周。\n{block}"

    @filter.llm_tool("revise_class_block")
    async def revise_class_block(self, event: AstrMessageEvent, block: str = "",
                                 start: str = "", end: str = ""):
        """改某个课块的上课/下课时间（如上午 3-4 节）。主人说「上午是 9:45 到 11:25」「7-8 节两点十分上」时用；只动时段，不动课程。

        Args:
            block (str): 课块编号，如 "3-4"、"7-8"
            start (str): 上课时间 HH:MM，可空
            end (str): 下课时间 HH:MM，可空
        """
        ok, msg = self._schedule.set_block(block, start=start, end=end)
        logger.info("[课表] 改课块 %s ok=%s：%s", block, ok, msg)
        return msg

    @filter.llm_tool("revise_course")
    async def revise_course(self, event: AstrMessageEvent, name: str = "",
                            weekday: str = "", start_section: str = "",
                            end_section: str = "", location: str = "",
                            parity: str = "", week_range: str = ""):
        """改某门课的时间/地点/周次（如「模电挪到周四」「马原换教室」）。只改传了的字段，其余保持。

        Args:
            name (str): 课程名或简称，如 模电、马原、大物
            weekday (str): 周几 1-7，可空
            start_section (str): 开始节次，可空
            end_section (str): 结束节次，可空
            location (str): 教室，可空
            parity (str): all/even/odd，可空
            week_range (str): 周次范围如 1-12，可空
        """
        def _int(v):
            v = str(v or "").strip()
            if not v:
                return 0
            try:
                return int(v)
            except ValueError:
                return -1

        wd, st, en = _int(weekday), _int(start_section), _int(end_section)
        if wd < 0 or st < 0 or en < 0:
            return "周几和节次要写数字，比如周几 3、开始节次 5。"
        ok, msg = self._schedule.update_course(
            name, weekday=wd, start=st, end=en, location=location,
            parity=parity, week_range=week_range)
        logger.info("[课表] 改课程 %s ok=%s：%s", name, ok, msg)
        return msg

    @filter.llm_tool("task_list")
    async def task_list(self, event: AstrMessageEvent):
        """查看当前生活任务（待确认/已排期/已提醒/已延后）及每条任务的来源、状态和排期理由。主人问「我有什么待办」「快递任务到哪一步了」时用。"""
        return self.task_engine.format_list()

    @filter.llm_tool("task_confirm")
    async def task_confirm(self, event: AstrMessageEvent, task_id: str = "",
                           note: str = ""):
        """确认一条待办并排期（默认最新一条）。主人说「确认」「帮我排上」「顺路去取」时用。排期依据是 task_context.json 里的下课/关门/步行时间，不是念头阈值。

        Args:
            task_id (str): 任务 id，可留空表示最新一条
            note (str): 备注，可留空
        """
        return self.task_engine.tool_confirm(task_id=task_id, note=note)

    @filter.llm_tool("task_done")
    async def task_done(self, event: AstrMessageEvent, task_id: str = ""):
        """把一条任务标记为已取/已办并归档（默认最新一条）。主人说「取到了」「办完了」时用。

        Args:
            task_id (str): 任务 id，可留空表示最新一条
        """
        return self.task_engine.tool_done(task_id=task_id)

    @filter.llm_tool("task_ignore")
    async def task_ignore(self, event: AstrMessageEvent, task_id: str = ""):
        """忽略一条任务，之后不再提醒（默认最新一条）。主人说「不取了」「忽略」时用。

        Args:
            task_id (str): 任务 id，可留空表示最新一条
        """
        return self.task_engine.tool_ignore(task_id=task_id)

    @filter.llm_tool("task_set_context")
    async def task_set_context(self, event: AstrMessageEvent, class_end: str = "",
                               station_close: str = "",
                               walk_minutes: str = "",
                               pickup_location: str = ""):
        """设置生活任务情境（课表下课时间、驿站关门时间、步行分钟数、取件地点）。主人说「我下午四点下课」「驿站六点关门」「走过去八分钟」时用；只写本机 task_context.json。

        Args:
            class_end (str): 下课时间 HH:MM，如 16:00
            station_close (str): 驿站关门时间 HH:MM，如 18:00
            walk_minutes (str): 步行分钟数，如 8
            pickup_location (str): 取件地点，如 菜鸟驿站
        """
        patch = {}
        if class_end:
            patch["class_end"] = class_end.strip()
        if station_close:
            patch["station_close"] = station_close.strip()
        if walk_minutes:
            try:
                patch["walk_minutes"] = max(1, int(walk_minutes))
            except ValueError:
                return "步行分钟数需要是整数。"
        if pickup_location:
            patch["pickup_location"] = pickup_location.strip()
        if not patch:
            return "没有可更新的情境字段。"
        ctx = self.task_engine.set_context(**patch)
        return ("任务情境已更新："
                f"下课 {ctx.get('class_end')}，驿站关门 {ctx.get('station_close')}，"
                f"步行 {ctx.get('walk_minutes')} 分钟，地点 {ctx.get('pickup_location')}。")

    @staticmethod
    def _origin_group_id(self, origin: str) -> str:
        """从群会话的 origin 里取群号（qq:GroupMessage:<发言人号>_<群号>）。"""
        parts = str(origin or "").split(":")
        if len(parts) < 3 or parts[1] != "GroupMessage":
            return ""
        tail = parts[2]
        return tail.rsplit("_", 1)[-1] if "_" in tail else ""

    def _pick_ctx_rows(self, ids: list, minutes: int, limit: int):
        """按群取候选→去噪→密度自适应，返回 (rows, 候选数, 去噪数, 是否大群)。"""
        store = getattr(self, "_transcript", None)
        if store is None:
            return [], 0, 0, False
        since = time.time() - max(1, int(minutes)) * 60
        # 先多取一批候选再筛：90 分钟的大群里表情包和"？"能占四分之一，
        # 直接 recent(limit=20) 会让真正在聊的事被噪音挤出窗口。
        cand = store.recent(group_ids=ids, since=since, limit=200)
        widened = False
        if cand and len([it for it in cand if it.get("role") != "assistant"]) < 4:
            # 窗口内太冷清：群里隔了一小时没人说话时，纯时间窗会把她眼睛遮住
            # （19:40 实测：90 分钟里只剩一条"在不？"，17:36 那段全在窗外，
            # 于是她说"再往前就没啥了"——不是串群，是根本没看见）。放宽成
            # "最近若干条"，让消息自己的时间戳说明跨度。
            wider = store.recent(group_ids=ids, limit=max(40, int(limit) * 3))
            if len(wider) > len(cand):
                cand = wider
                widened = True
        if not cand:
            return [], 0, 0, False
        keep = [it for it in cand if self._ctx_worthy(it)]
        # 密度自适应：人少（多是小群/低活跃）按时间窗整段带上；人多（大群刷屏）
        # 才启用"只留有信息量的那几条"，避免把别人的闲聊和表情包全灌进来。
        # 放宽过的不算大群——那是几小时的存量被拉进来，不是同一时刻刷屏。
        dense = (False if widened else
                 len([it for it in cand if it.get("role") != "assistant"]) > 40)
        if dense:
            hot = [it for it in keep if self._ctx_hot(it)]
            if len(hot) >= limit:
                rows = hot[-limit:]
            else:
                _ids = {id(it) for it in hot}
                rows = (hot + [it for it in keep if id(it) not in _ids]
                        )[-limit:]
        else:
            rows = keep[-limit:]
        return rows, len(cand), len(keep), dense

    @staticmethod
    def _render_ctx_rows(rows: list) -> list:
        """把若干条记录渲染成「时:分 谁：说了什么」的行。

        跨天的要补上日期：窗口放宽后会带出前几天的记录，一条光秃秃的
        "09:20" 会被读成"今早刚说的"。
        """
        lines = []
        _today = time.strftime("%Y-%m-%d")
        for it in rows:
            ts = float(it.get("ts") or 0)
            when = time.strftime("%H:%M", time.localtime(ts))
            if time.strftime("%Y-%m-%d", time.localtime(ts)) != _today:
                when = time.strftime("%m-%d ", time.localtime(ts)) + when
            if it.get("role") == "assistant":
                who = "你自己"
            else:
                who = str(it.get("sender_name") or "").strip() or "某人"
            body = " ".join(str(it.get("content") or "").split())
            if len(body) > 40:
                body = body[:40] + "…"
            lines.append(f"{when} {who}：{body}")
        return lines

    def _group_recent_block(self, origin: str, minutes: int = 90,
                            limit: int = 20, gids: list | None = None,
                            in_private: bool = False) -> str:
        """群里没 @ 我时的那些话，补成一段背景。

        为什么必须有：框架只在被唤醒时才调 LLM，没被 @ 的群消息一生都不进
        上下文。于是被叫到名字的那一刻，她手里只有"此刻这几句"，前面的讨论
        已经断了——表现为"被 @ 了才看上下文，接不上之前的话"。
        这里补的是那一段断层，不是记忆摘要，是原话。

        in_private=True 时补齐的是"私聊里问她群里刚才聊了什么"这一场景：
        实测那几轮她一次都没主动调 recall_transcript（[recall-diag] 挂零），
        所以不能只给她一个可选工具，得把群背景直接摆在她面前。
        """
        ids = [str(g) for g in (gids or []) if str(g)]
        if not ids:
            _g = self._origin_group_id(origin)
            if _g:
                ids = [_g]
        if not ids:
            return ""
        # 多群必须分开渲染。合并成一段她就分不清哪句是哪个群说的：私聊问
        # "群里刚才聊什么"时会把 A 群的事当成 B 群的答出去（11-13 加了参赛
        # 团队群 900000002 之后才暴露——此前只有 900000001 一个群，掩盖了）。
        if len(ids) > 1:
            per = max(6, int(limit) // len(ids))
            groups = []
            for gid in ids:
                rows, nc, nk, dense = self._pick_ctx_rows([gid], minutes, per)
                if not rows:
                    continue
                last = max(float(it.get("ts", 0) or 0) for it in rows)
                groups.append((last, gid, rows, nc, nk, dense))
            if not groups:
                return ""
            groups.sort(key=lambda g: -g[0])      # 最近在聊的群排最前
            lines = ["【你所在的群刚才在聊，按群分开列】"
                     if not in_private else
                     "【你待的群刚才在聊，按群分开列（是群里的原话，不是咱俩私聊的）】"]
            for i, (_last, gid, rows, nc, nk, dense) in enumerate(groups):
                tag = "最近在聊" if i == 0 else "另一个群"
                lines.append(f"—— 群 {gid}（{tag}） ——")
                lines.extend(self._render_ctx_rows(rows))
                logger.info(
                    "[group-ctx] gid=%s 候选 %d 去噪 %d 注入 %d 大群=%s 私聊=%s",
                    gid, nc, nk, len(rows), dense, in_private)
            lines.append("（被问到某个群的事就照那个群的那一段答；别把 A 群的事"
                         "说成 B 群的，也别混成咱俩私聊里的话。）")
            return "\n".join(lines)
        rows, nc, nk, dense = self._pick_ctx_rows(ids, minutes, limit)
        if not rows:
            return ""
        if in_private:
            lines = ["【你待的群里刚才在聊（这是群里的原话，不是咱俩私聊的）】"]
        else:
            lines = ["【群里刚才在聊（你没被点到时的原话）】"]
        lines.extend(self._render_ctx_rows(rows))
        if in_private:
            lines.append("（被问到群里的事就照这里答；这些不是冲你说的，"
                         "别混成咱俩私聊里的话。）")
        else:
            lines.append("（这是背景：别把这些当成是冲你说的；被点到时顺着这里的话接。）")
        logger.info("[group-ctx] gids=%s 候选 %d 去噪 %d 注入 %d 大群=%s 私聊=%s",
                    ",".join(ids), nc, nk, len(rows), dense, in_private)
        return "\n".join(lines)

    # 群背景要丢掉的：纯表情/纯图/过短/纯符号，以及只有笑声的附和。
    _CTX_NOISE_PREFIX = ("[QQ黄脸表情", "[图片", "[表情", "[语音", "[视频",
                         "[文件", "[QQ")
    _CTX_NOISE_EXACT = ("，", "。", "？", "！", "嗯", "哦", "噢", "哈", "好",
                        "收到", "+1", "233", "草", "可爱", "笑死")
    # 值得留下的信号词：提到她自己、被 @、以及有事发生（情绪/事件/求助）。
    _CTX_SIGNAL_WORDS = ("@", "小满", "识海", "竞赛", "考试", "测验", "面试",
                         "作业", "项目", "答辩", "论文", "实验", "报告", "ddl",
                         "截止", "赶", "急", "压力", "崩溃", "烦", "累", "难受",
                         "吵架", "生气", "开心", "高兴", "难过", "哭", "救命",
                         "帮我", "求助", "怎么办", "完蛋", "搞砸")

    def _ctx_worthy(self, it: dict) -> bool:
        """这条值不值得进群背景：先剔噪音，再留她自己说的话。"""
        body = " ".join(str(it.get("content") or "").split())
        if not body:
            return False
        if str(it.get("role") or "") == "assistant":
            return True                     # 她自己说过的话本身就是上下文
        if any(body.startswith(p) for p in self._CTX_NOISE_PREFIX):
            return False
        if body in self._CTX_NOISE_EXACT:
            return False
        if len(body) < 3:
            return False                    # "，""？""嗯"这类凑数的不算一句话
        return True

    def _ctx_hot(self, it: dict) -> bool:
        """大群刷屏时的加权：命中信号词优先，她自己说的永远优先。"""
        if str(it.get("role") or "") == "assistant":
            return True
        body = str(it.get("content") or "")
        return any(w in body for w in self._CTX_SIGNAL_WORDS)

    def _owner_group_ids(self) -> list:
        """主人自己待过的群号——从会话分片键里解析（qq:GroupMessage:<号>_<群号>）。

        用它的理由：群里每个人的 origin 都不一样（都带自己号），只按当前 origin
        检索，等于"这个群里的话只有我自己说的算数"，别人讲的全看不见。
        """
        out: list = []
        try:
            items = getattr(self._sess, "items", None) or {}
        except Exception:  # noqa: BLE001
            return out
        owner = str(getattr(self, "owner_qid", "") or "")
        for key in list(items.keys()):
            parts = str(key).split(":")
            if len(parts) < 3 or parts[1] != "GroupMessage":
                continue
            tail = parts[2]
            if "_" not in tail:
                continue
            sid, gid = tail.rsplit("_", 1)
            if sid == owner and gid and gid not in out:
                out.append(gid)
        return out

    def _group_ids_for(self, sender_id: str) -> list:
        """某个群成员自己待过的群号（私聊时用来补"他自己那个群"的背景）。

        为什么不复用 _owner_group_ids：那个只认主人号。队友私聊问她"这周进度
        到哪了"，她连群里说过什么都不知道就答不了——人明明在群里，一私聊就
        失忆。这里只给"他自己在的群"，不给别人的群，边界仍然是他本来就看得
        见的信息。
        """
        sid0 = str(sender_id or "").strip()
        out: list = []
        if not sid0:
            return out
        # 主路：逐字归档里这个号在哪些群发过言。会话分片只在这个会话"真进过
        # LLM"时才建，没被点名的群成员压根没有分片键——只查分片会永远空
        # （19:33 Echo 私聊问"我们聊过什么"整段空掉，就是这么来的）。
        try:
            for gid in (self._transcript.group_ids_of_sender(sid0) or []):
                gid = str(gid or "").strip()
                if gid and gid not in out:
                    out.append(gid)
        except Exception as e:  # noqa: BLE001
            logger.warning("[group-ctx] 按发送者查群失败: %s %s",
                           type(e).__name__, e)
        # 兜底：会话分片（归档缺失时仍能补上）
        try:
            items = getattr(self._sess, "items", None) or {}
        except Exception:  # noqa: BLE001
            items = {}
        for key in list(items.keys()):
            parts = str(key).split(":")
            if len(parts) < 3 or parts[1] != "GroupMessage":
                continue
            tail = parts[2]
            if "_" not in tail:
                continue
            _sid, gid = tail.rsplit("_", 1)
            if _sid == sid0 and gid and gid not in out:
                out.append(gid)
        return out

    @filter.llm_tool("recall_transcript")
    async def recall_transcript(self, event: AstrMessageEvent, keyword: str,
                               days: int = 30, role: str = ""):
        """检索你和对方过去对话的逐字原文。需要确认某句话当初到底怎么说、回忆某次具体对话时用；不是每轮都调，只在需要原话时用，返回内容不会常驻上下文。

        Args:
            keyword (str): 要找的关键词，如人名、地点、事情
            days (int): 往前找多少天，默认 30
            role (str): 可选，user 或 assistant，只看某一方
        """
        kw = str(keyword or "").strip()
        if not kw:
            return "需要给一个关键词才能检索原话。"
        since = None
        try:
            since = time.time() - max(1, int(days)) * 86400
        except (TypeError, ValueError):
            pass
        origin = str(getattr(event, "unified_msg_origin", "") or "")
        # origin 为空时不检索：否则 search 会退化成全库扫描，
        # 把别的会话（含主人私聊）的原话捞到当前这个人的上下文里。
        if not origin:
            return "这个会话没有可检索的记录。"
        is_owner = str(event.get_sender_id() or "") == str(self.owner_qid or "")
        r = (role or "").strip()
        if r not in ("user", "assistant"):
            r = None
        # 短期上下文连贯（2026-11-13 修）：原来只按当前 origin 检索，群里每个人
        # 的 origin 都带自己的号，于是"群里刚才聊了什么"在私聊里永远捞不到——
        # 数据其实都在库（group_id 有值），是被检索范围卡死的，不是没记。
        # 现在对主人开放"他待过的群"：他自己是数据所有者，跨自己的两个场子
        # 取回原话不涉及别人的隐私；别人来问仍然只看自己的会话。
        group_ids = self._owner_group_ids() if is_owner else None
        rows = await asyncio.to_thread(
            self._transcript.search, kw,
            origin=origin, group_ids=group_ids, since=since, role=r,
            limit=5, snippet=200)
        # [recall-diag] 方案 A 的使用率指标：原文不再进注入，全靠这个工具取回。
        # 若调用率长期接近零，则"省钱"成立而"记得原话"失效——这比缓存命中率低
        # 更严重；且它不受重启与前缀断裂影响，可与 cache-diag 独立地读。
        logger.info(
            "[recall-diag] kw=%r days=%s role=%s owner=%s groups=%s hit=%d",
            kw, days, r or "-", is_owner, ",".join(group_ids or []) or "-",
            len(rows),
        )
        if not rows:
            return f"没找到和「{kw}」有关的原话。"
        who_user = "鑫鑫" if is_owner else "对方"
        lines = ["【逐字原话检索】关键词：" + kw]
        for it in rows:
            when = time.strftime("%m-%d %H:%M", time.localtime(it.get("ts", 0)))
            if it.get("role") == "user":
                # 群里那条是别人说的，名字按当时的发言人走，不能一律算成鑫鑫
                nm = str(it.get("sender_name") or "").strip()
                who = (nm or who_user) if it.get("group_id") else who_user
            else:
                who = "小满"
            body = str(it.get("content", "") or "")
            # 非本人视角：原话里可能带着主人的专名、号码、具体日期。
            # 按 D2 改写（去专名保轮廓），既守得住又能回答"当时大概说了什么"。
            if not is_owner:
                try:
                    body = self._mem_disclose(body, 2) or "（这段涉及别人的私事，跳过）"
                except Exception:  # noqa: BLE001
                    body = "（这段涉及别人的私事，跳过）"
            tag = (f"（{it.get('kind')}）"
                   if it.get("kind") not in (None, "text") else "")
            # 跨会话检索时，必须标出这句是在哪个场子说的——否则她会在私聊里
            # 把群里别人说的话当成"咱俩刚才聊的"。
            where = ""
            if group_ids:
                where = "（群里）" if it.get("group_id") else ""
                name = str(it.get("sender_name") or "").strip()
                if where and name and it.get("role") == "user":
                    where = f"（群里·{name}）"
            lines.append(f"{when}{where} {who}{tag}：{body}")
        lines.append("（这些是当时的逐字原文，可直接引用；没列出的不要补编。）")
        return "\n".join(lines)

    @filter.llm_tool("remember_commitment")
    async def remember_commitment(self, event: AstrMessageEvent, text: str,
                                  when: str = ""):
        """把「他让你到点提醒他的事」记进承诺账簿，到点你自己主动提醒他。他说「帮我记着」「别忘了」「到时候提醒我」并带具体时间时用；「改天」「回头」这类含糊时间不要记。

        Args:
            text (str): 这件事本身，用他的原话，一句话；不要把时间再抄一遍
            when (str): 时间原话，如「明天8点」「周三下午三点」「11月15日9点」
        """
        body = str(text or "").strip()
        if not body:
            return "要记的事还是空的，你先把事情说出来我再记。"
        try:
            tag = self._mem_owner_tag(
                str(event.get_sender_id() or ""),
                str(getattr(event, "unified_msg_origin", "") or ""))
        except Exception:  # noqa: BLE001
            tag = "owner"
        ledger = getattr(self, "_commit", None)
        if ledger is None:
            return "账簿这会儿没打开，晚点再让我记。"
        ok, msg = ledger.remember(
            tag, body, str(when or "").strip(),
            src=str(getattr(event, "unified_msg_origin", "") or ""))
        if ok:
            logger.info("[commit] 工具立账 tag=%s when=%s 内容=%.40s",
                        tag, str(when or "").strip(), body)
        else:
            logger.info("[commit] 工具立账被拒：%s", msg)
        return msg

    @filter.llm_tool("commitment_list")
    async def commitment_list(self, event: AstrMessageEvent,
                              include_closed: bool = False):
        """看承诺账簿里现在有哪些事、各自什么时候到。要确认"我到底答应过他什么"，或改之前先看编号时用。

        Args:
            include_closed (bool): 连已经取消/已完成的一起列，默认只看还没做完的
        """
        ledger = getattr(self, "_commit", None)
        if ledger is None:
            return "账簿这会儿没打开，晚点再看。"
        try:
            tag = self._mem_owner_tag(
                str(event.get_sender_id() or ""),
                str(getattr(event, "unified_msg_origin", "") or ""))
        except Exception:  # noqa: BLE001
            tag = "owner"
        rows = ledger.list_rows(tag, bool(include_closed))
        if not rows:
            return "账簿里现在是空的，我最近没答应过要提醒你什么。"
        now = time.time()
        lines = []
        for x in rows[:20]:
            if not x.due_ts:
                when = "没说时间"
            elif x.due_ts < now:
                when = "已经过了"
            else:
                when = time.strftime("%m-%d %H:%M", time.localtime(x.due_ts))
            flag = "" if x.status == "open" else "（%s）" % x.status
            lines.append("- [%s] %s｜%s%s" % (x.cid, x.text, when, flag))
        logger.info("[commit] 列账 tag=%s n=%d", tag, len(rows))
        return "账簿里现在有这些：\n" + "\n".join(lines) + "\n（要改用编号告诉我，别猜。）"

    @filter.llm_tool("commitment_update")
    async def commitment_update(self, event: AstrMessageEvent, key: str,
                                text: str = "", when: str = "",
                                repeat: str = ""):
        """改一条已经记下的承诺：换说法、改时间、改重复频率。先 commitment_list 拿编号，或用原话里的几个字定位。

        Args:
            key (str): 编号（cm:xxxx）或原话里的关键词
            text (str): 改后的说法；不改说法就留空
            when (str): 新的时间原话，如「明天8点」「周二晚17:30」；不改时间就留空
            repeat (str): weekly=每周 / daily=每天 / none=改回一次性；不改就留空
        """
        ledger = getattr(self, "_commit", None)
        if ledger is None:
            return "账簿这会儿没打开，晚点再改。"
        try:
            tag = self._mem_owner_tag(
                str(event.get_sender_id() or ""),
                str(getattr(event, "unified_msg_origin", "") or ""))
        except Exception:  # noqa: BLE001
            tag = "owner"
        hits = ledger.find(tag, key)
        if not hits:
            return "账簿里没找到对得上的，先 commitment_list 看一下编号。"
        if len(hits) > 1:
            lines = ["有 %d 条都对得上，你要改哪条：" % len(hits)]
            for x in hits[:8]:
                lines.append("- [%s] %s" % (x.cid, x.text))
            return "\n".join(lines)
        parts = []
        if text or when:
            ok, msg = ledger.revise(hits[0].cid, text, when)
            if not ok:
                return msg
            parts.append(msg)
        if repeat:
            ok, msg = ledger.set_repeat(hits[0].cid, repeat)
            if not ok:
                return msg
            parts.append(msg)
        if not parts:
            return "要改什么你还没说——换说法放 text，改时间放 when，改重复放 repeat。"
        logger.info("[commit] 改账 cid=%s text=%.30s when=%s repeat=%s",
                    hits[0].cid, text, when, repeat)
        return "；".join(parts)

    @filter.llm_tool("commitment_delete")
    async def commitment_delete(self, event: AstrMessageEvent, key: str,
                                hard: bool = False):
        """把一条承诺从账簿上撤掉。他说"那条不用提醒了"，或者你记错了要删时用。

        Args:
            key (str): 编号（cm:xxxx）或原话里的关键词
            hard (bool): 默认只标记取消（留痕）；他明确说"彻底删掉"才给 true
        """
        ledger = getattr(self, "_commit", None)
        if ledger is None:
            return "账簿这会儿没打开，晚点再删。"
        try:
            tag = self._mem_owner_tag(
                str(event.get_sender_id() or ""),
                str(getattr(event, "unified_msg_origin", "") or ""))
        except Exception:  # noqa: BLE001
            tag = "owner"
        hits = ledger.find(tag, key)
        if not hits:
            return "账簿里没找到对得上的，先 commitment_list 看一下编号。"
        if len(hits) > 1:
            lines = ["有 %d 条都对得上，你要删哪条：" % len(hits)]
            for x in hits[:8]:
                lines.append("- [%s] %s" % (x.cid, x.text))
            return "\n".join(lines)
        it = hits[0]
        ok = ledger.remove(it.cid, bool(hard))
        if ok:
            logger.info("[commit] 删账 cid=%s hard=%s 内容=%.30s",
                        it.cid, hard, it.text)
            return "撤掉了：%s。" % it.text
        return "这条没删掉，账簿那边出错了，晚点再试。"