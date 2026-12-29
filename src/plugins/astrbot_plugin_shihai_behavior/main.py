"""识海行为与适配总成（astrbot_plugin_shihai_behavior）——//。

分层契约（数据目录 data/plugin_data/shihai/，契约目录名不随插件改名变化）：
    读 mind_state.json ← 核心 astrbot_plugin_shihai（z(t) 快照 + fire_pending）
    写 shihai_fired.json → 核心（主动消息发送回执，核心下一 tick 消费）

本插件 = 识海行为与适配的统一出口：
    · 行为模块：涌现行为空间（behaviors.json）+ 策略π + 意图包出口 + 主动执行
    · 工具箱套件：告状/传话/余额/语音听说唱/QQ动作/短记忆/控制台（suite.py）
    · RVC 翻唱（cover.py，love/happy 阈值驱动）
    · 画图（draw.py，通义万相）

涌现接口：behaviors.json 每个行为声明触发条件（情绪/目标阈值、锚点类型），
行为由动力学状态自然涌现；增删行为改文件或调 behavior_tune，无需改代码。
调参接口：WebUI 配置（β/固定指令/生成参数 + 五套件组 + 翻唱/画图组）
+ behavior_list / behavior_tune / behavior_fire_now / cover_tune 工具。
"""

from __future__ import annotations
from ._paths import REPO

import asyncio
import hashlib
import json
import os
import random
import re
import socket
import sys
import time
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional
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
from .modules import nav_guard as nav_mod
from .modules import social_context as social_mod
from .modules import utterance_mode as utterance_mod
from .modules import douyin_patrol as patrol_mod
from .modules import douyin_watch as watch_mod
from .modules import channels as channels_mod
from .modules import chess as chess_mod
from .modules import will as will_mod
from .modules import self_book as book_mod
from .modules import self_drive as selfdrive_mod
from .modules import novelty as novelty_mod
from .modules import topic_seed as topic_mod
from .modules import asr as asr_mod
from .modules import agenda_check as agenda_mod
from .modules import context_builder as ctx_builder
from .modules import app_push as app_push_mod
from .modules import reconnect_greet as reconnect_mod
from .modules import phone_claims as phone_mod
from .modules import draw_truth as drawtruth_mod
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
# 她下一轮读到就继续照着写，形成自我强化 —— 所以在出口就整行删掉。
_USER_DIALOGUE_RE = re.compile(r"(?m)^\s*用户[：:][^\n]*$")

# 当轮注入（时间戳 + 旧事 + 记忆 + 片段）拼在 user 消息末尾，框架会把它一起存进历史。
# 下一轮再读一遍就是纯浪费——它只对生成它的那一轮有用。裁剪历史时按这个标记截断。
_TIME_INJECT_RE = re.compile(r"\n[（(]现在是[^\n]*[）)][\s\S]*$")

# 时间戳不能挂在消息末尾：模型读完正文才看到时间，优先级等于零。
# 历史里每条消息统一在**开头**带一个〔月-日 时:分〕：user 的戳从注入点搬来，
# assistant 的戳用前一条 user 的戳补齐——不补的话她"记得自己说过"却不知道哪天说的。
# 补完一字不改（不重算相对时间），历史前缀稳定，DeepSeek 前缀缓存照样命中。
_STAMP_HEAD_RE = re.compile(r"^〔(\d{2}-\d{2} \d{2}:\d{2})〕")
_STAMP_TAIL_RE = re.compile(r"\n〔(\d{2}-\d{2} \d{2}:\d{2})〕\s*$")


# 场景注册表与纯函数模块
from .scene_registry import (load_registry, new_registry, render_label,  # noqa: E402
                               render_list as sbp_render_list, resolve as sbp_resolve)
from .audience_gate import gate as sbp_gate  # noqa: E402

# GROUP_群目标只认十位群号。
# 教训：工具参数叫"场景1/2/3"，群名又叫「软创赛实验场景1/2/3」——两套编号同形不同义。
# 她 12:52 被要求去"家人群"，填的是 '场景1'，因为"1"在她脑子里就是第一个群。
# 只要还允许填"场景2"这种说法就必然再撞。所以编号匹配和群名匹配全部删掉。
def resolve_group_target(raw, whitelist, names=None):
    """接受群名原文或群号。返回 (gid, 错误文案)。GROUP_MSG_V7
"""
    s = re.sub(r"\s+", "", str(raw or ""))
    known = dict(names or {})
    table = {gid: (known.get(gid) or wname) for gid, wname in (whitelist or {}).items()}
    if s and s.isdigit() and s in (whitelist or {}):
        return s, ""
    for gid, name in table.items():
        if s and (s == name or s == (known.get(gid) or "")):
            return gid, ""
    rows = ["%s（%s）" % (name, gid) for gid, name in table.items()]
    err = ("哪个群？写群名或群号都行，就这三个：\n"
           + "\n".join("- " + r for r in rows))
    return "", err


def _with_stamp(text: str, stamp: str = "") -> tuple:
    """把〔mm-dd hh:mm〕摆到消息开头，返回（新文本, 该条的戳）。

    幂等：已经以戳开头的原样返回；末尾的戳只搬一次；都没有才用传入的 stamp 补。

"""
    s = str(text or "")
    if not s:
        return s, ""
    m = _STAMP_HEAD_RE.match(s)
    if m:
        return s, m.group(1)
    m = _STAMP_TAIL_RE.search(s)
    if m:
        return (m.group(0).strip() + "\n" + s[:m.start()].rstrip()), m.group(1)
    if stamp:
        return f"〔{stamp}〕\n{s}", stamp
    return s, ""

# AstrBot 每轮往消息尾部注 <system_reminder>Current datetime: …</system_reminder>。
# 这是纯机器时间戳，对模型没有任何信息价值，但框架会把它随消息一起写进历史，
# 只在这种「剥完还剩内容」的情况下才替换，避免整条消息被清空导致上游 400。
_SYSREMIND_RE = re.compile(r"<system_reminder>[\s\S]*?</system_reminder>")

# 图片附件落进历史时只是一行本地路径文本，真图是走 image_urls 交给模型看的，
# 这行路径对模型没有任何信息，纯占字符。换成占位符。
_IMG_PATH_RE = re.compile(r"^\s*\[Image Attachment:[^\]]*\]")

# 日记正文（写完后作为 tool 结果进历史）每轮都要重读全文，而且会随天数累积。
# 只留开头当索引，想知道全文让它调 read_diary —— 那才是按需付费。
_DIARY_KEEP = 120


def _shrink_machine_ctx(text: str) -> tuple[str, int]:
    """压掉历史里对模型没有信息价值的机器账，返回（新文本, 省下的字符数）。
"""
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

# 一旦条数卡在 50 附近，每轮都要从头部滚掉 1 条 —— messages 的第一条每轮都变，
# 再往上加多少工具固定都白费。
# 现在：上限 120 条，只有超了才一次性砍到 80 条。120→80 之间完全不截，
# messages 只往后追加，前缀能一路命中；只在跨过 120 的那一轮付一次全 miss。
# 历史条数变长不心疼：命中价是未命中的 1/50，多带 3000 字符历史约 0.00002 元/轮。
CTX_MAX_MSGS = 120
CTX_TRIM_TO = 80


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

        self.setup_dafeiyu_core(context)
        # —— 画图模块（输出目录常量不变）—— #
        self.setup_draw()

        # —— 行为模块 —— #
        data_dir = Path(get_astrbot_plugin_data_path()) / STATE_DIR_NAME
        data_dir.mkdir(parents=True, exist_ok=True)
        self.state_path = str(data_dir / "mind_state.json")
        self.fired_path = str(data_dir / "shihai_fired.json")

        # 唱过晴天就次次晴天、说好的事临场又换"。这些毛病同源——_generate 的
        # 原料只有她自己的历史对话，没有新料，也没有"别重复上次"的约束。
        self._novelty = novelty_mod.Novelty(
            data_dir, plugin_dir=Path(__file__).parent)

        # 可以是她这一段的感受、刷的抖音、感兴趣的事，但也别太空太假」）。

        # 给了自由又没给料，模型就顺手续编一段没发生过的事。这里把盘上真有的四类
        # 素材（刷到的视频 / 她自己写的 / 本子上想做的 / 今天真发生的）摆给她挑，
        # 生成后再核对这句话到底落到了哪一条上——落不住的按空话拦掉。
        self._topic = topic_mod.TopicSeed(
            data_dir, book_fn=lambda: book_mod.open_rows())
        self._topic.events_fn = self._today_events


        # 她自己最后说出去的话。分数不在这里自动算——两边放一起，事后人工或
        # 另跑模型评，免得自己给自己打分。
        self.snf_path = str(data_dir / "snf_samples.jsonl")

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

        # 主动消息不再固定发 QQ —— 谁从哪个端口说话，就记哪个端口的会话，
        # 攒满念头时优先发回主通道。登记文件 channels.json 只记 umo，不记内容。
        self.channels = channels_mod.ChannelRegistry(
            data_dir / "channels.json",
            primary=str(self.config.get("primary_channel", "webchat")),
            owner_qid=self.owner_qid)
        self.sender.target_resolver = self.channels.primary_target
        # 课表实例先建：快递待办的"几点下课去取"要算今天的最后一节课

        self._schedule = ScheduleStore(
            json_path=Path(__file__).parent / "schedule.json",
            fired_path=data_dir / "schedule_fired.json",
            watcher_interval=self.watcher_interval)
        self.task_engine = TaskEngine(
            data_dir,
            send_text=self.sender.send,
            schedule=self._schedule,
            sms_records_path=Path(get_astrbot_plugin_data_path()) / "shihai_sms" / "sms_records.json")
        # 自主动手（内驱力）：没人说话时自己找事做，只留痕、默认不外发。
        # 见 modules/self_drive.py 顶部的三道闸说明；账本 self_ledger.jsonl。
        self._selfdrive = selfdrive_mod.SelfDrive(self, data_dir)


        # 启动时跑一次静态守卫——全仓只允许 modules/will.py 写 will_state.json，
        # 发现第二个写入方就记日志（不改别人的代码，但要看得见）。
        try:
            _off = will_mod.guard_unique_writer(Path(__file__).parent)
            if _off:
                logger.warning(f"[will] 意愿格出现第二个写入方：{_off}")
            else:
                logger.info("[will] 意愿格唯一写入方检查通过")
        except Exception as e:  # noqa: BLE001 - 守卫失败不许拦启动
            logger.debug(f"[will] 唯一写入方检查失败: {type(e).__name__} {e}")

        # 提示词瘦身：指令只留"情绪一句、记忆引用一句、时间纪律一句、边界一句"。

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
            "只输出要发给鑫鑫的那一句话，像平时聊天一样自然；情绪贴合「此刻情绪」；"
            "开口可以是任何话题：看到的东西、自己的想法、天气、吃了什么、突然想到的事——"
            "不一定非要从记忆里找由头，也可以就是单纯想找他说句话；"
            "不要每次都翻旧账、提上次聊天的事，太像在写日记；"
            "几小时/几天前的事已是过去，明显已完成的别追问或催促；"
            "不要引号、不要解释、不要刷表情、不要提及本包字段或数值。"))

        self._watcher_task: Optional[asyncio.Task] = None
        # 同一会话里新消息到达时，用来取消上一条还没发完的回复
        self._reply_tasks: Dict[str, tuple[asyncio.Task, AstrMessageEvent]] = {}
        # 当前焦点对象：{会话串: (对象词, 记录时刻)}，只给鑫鑫会话用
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

        # 跟正在聊的事毫无关系，而且事后自己也记不得说过。
        try:
            self.sender.archiver = self._archive_proactive
            self.sender.recent_reader = self._recent_dialog
        except Exception as e:
            logger.warning(f"[识海行为] 主动发送回调挂载失败: {type(e).__name__} {e}")
        self._watcher_task = asyncio.create_task(self._watch_loop())
        asyncio.create_task(self._purge_stale_future_tasks())
        # 抖音评论自动巡逻：自己看评论、自己回（发布仍要鑫鑫的口令/验证码）

        # 省下的正是 reasoning 那 81% 的输出。配空=走会话模型。
        _bg_pid = self.cfg("toolbox", "bg_provider_id", "") or ""
        try:
            self._patrol = patrol_mod.DouyinPatrol(
                self.context,
                enabled=_as_bool(self.config.get("douyin_autoreply", True), True),
                sender=self.sender,   # 12:00 汇报要私聊发给鑫鑫
                bg_provider_id=_bg_pid)
            self._patrol.start()
        except Exception as e:  # noqa: BLE001 - 巡逻起不来不能拖垮插件
            logger.warning(f"[识海行为] 评论巡逻启动失败: {type(e).__name__} {e}")

        # 和 patrol 不冲突：它没有任何对外动作，只调 feed。
        try:
            self._watch = watch_mod.DouyinWatch(
                self.context,
                sender=self.sender,          # 做完之后用它私聊告诉鑫鑫
                enabled=_as_bool(self.config.get("douyin_watch", True), True),
                bg_provider_id=_bg_pid)
            self._watch.start()
        except Exception as e:  # noqa: BLE001 - 刷不刷都不能拖垮插件
            logger.warning(f"[识海行为] 定时刷启动失败: {type(e).__name__} {e}")
        logger.info("[识海行为] 涌现行为看门狗已启动（%ds/轮，注册行为 %d 个）",
                    self.watcher_interval, len(self.behaviors))
        # 自检拆成方法：init 时先跑一次，全部插件加载完再跑一次（见 dafeiyu_core
        # 的 on_astrbot_loaded）。第一版只在 init 跑，那时 shihai_phone、web_searcher
        # 还没注册，名单里的 phone_control / web_search* 就被误报成"不存在"。
        self._tool_gateway_selfcheck("启动")

        # 提前加载，别等第一条语音进来才现拉，那一下会把整条回复卡到 40 秒开外。

        # 用独立 daemon 线程而不是 asyncio.to_thread：后者走的是默认线程池，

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
        try:
            chess_mod.shutdown_engine()  # 象棋引擎是常驻子进程，插件卸载要回收
        except Exception as e:  # noqa: BLE001
            logger.warning(f"[识海行为] 象棋引擎关闭失败: {type(e).__name__} {e}")
        await super().terminate()  # 套件清理

    async def _purge_stale_future_tasks(self):
        """启动后等 cron_manager 就绪，自动删除错过执行、已过期的一次性任务。

    正常触发的一次性任务框架会自行删除；这里兜底“到点没跑成（misfire）”而残留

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
        """从一次性任务取计划执行时间（payload.run_at 优先，其次 cron 字段）。
"""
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
        """给所有自主出口共用的人格底座，避免每个生成路径各写一套“你是谁”。
"""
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
        """本刻真正能执行的出口。行为层只在这里面挑，避免选中了却跑不动。
"""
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
        """选行为：优先避开刚用过的出口，实在没有才回退到全量候选。
"""
        now = time.time()
        self._boot_rounds += 1
        phi_warm = min(1.0, max(0.0, (self._boot_rounds - 1) / float(self.boot_warm_rounds)))
        kinds = [a.get("kind", "") for a in anchors]
        caps = self._available_needs()
        usable = [b for b in self.behaviors
                  if now - self._action_last_at.get(str(b.get("id", "")), 0.0)
                  >= int(b.get("cooldown", self.action_cooldown))]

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
                    # StarMetadata 上没有 engine 字段（只有 star_cls=插件实例）。
                    # 老写法 getattr(star, "engine") 恒为 None，于是永远回落到读
                    # mind_state.json —— 那个文件里没有 g_active / recent_talks，
                    # 结果"记得的事"766 轮全是"无"。这里先取插件实例，再取 engine，

                    inst = getattr(star, "star_cls", None)
                    engine = getattr(inst, "engine", None) if inst is not None else None
                    if engine is None:
                        engine = getattr(star, "engine", None)
                    if engine is not None and hasattr(engine, "snapshot"):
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
            # 超过 72h 的决策档案不再每轮注入（省 Token），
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

    def _snf_note(self, action: str, said: str, pending, anchor=None) -> None:
        """记一条自我叙述对账样本（只把两边并排放，不给自己打分）。

    画画、发说说、唱歌、抖音念头），不只 proactive。判定留给人事后做，
    以及她真正说出去的文本。

"""
        try:
            p = pending or {}
            row = {"ts": int(time.time()),
                   "action": str(action or ""),
                   "said": str(said or "")[:200],
                   "self_view": str(p.get("self_view", "") or "")[:200],
                   "why": str(p.get("reason", "") or "")[:120],
                   "anchor": str((anchor or {}).get("content", "") or "")[:80]}
            with open(self.snf_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
        except Exception as e:  # noqa: BLE001 - 记账失败不能挡住产出
            logger.debug(f"[识海行为] SNF 样本写入失败: {type(e).__name__} {e}")

    # ---------- 新消息打断旧回复 ----------

    def _drop_reply_task(self, key: str, task: asyncio.Task) -> None:
        entry = self._reply_tasks.get(key)
        if entry is not None and entry[0] is task:
            self._reply_tasks.pop(key, None)

    @staticmethod
    def _plain_user_text(text: str) -> str:
        """不能按 '<system_reminder>' 切半拿前半段：识海自己也会往 user 消息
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
        """比较用的归一化：去掉句首【语气】标注、空白和常见标点。
"""
        t = re.sub(r"^\s*【[^】]*】", "", str(text or ""))
        t = re.sub(r"[\s，。！？、,.!?：:；;“”\"'（）()…—\-]+", "", t)
        return t

    def _lines_alike(self, a: str, b: str) -> bool:
        """两句是否"已经是同一条"：4 字片段重叠 ≥0.6 就算重复。
"""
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
        """取出这一次真正发出去的文字（Record 等非文本组件跳过）。
"""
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
        from .dafeiyu_core import sanitize_meta_lines
        # 落库的是她真正说出去的那句：时间戳/括号独白必须在这里再剥一次，

        body = sanitize_meta_lines(
            strip_stage_directives(str(text or ""))).strip()
        if not body:
            return
        marked = f"（{tag}）{body}" if tag else body
        ok = await self._append_history(key, "assistant", marked)
        if ok:
            logger.info("[识海行为] 已把%s内容记进上下文：%s", tag, body[:40])

    # ---------- 主动出口补发队列（outbox） ----------

    OUTBOX_TTL = 1800.0   # 超过 30 分钟的主动消息不再补发：一句"该去晚班了"晚三小时送到是打扰

    def _outbox_file(self) -> Optional[Path]:
        """主动出口没送出去的内容暂存盘上的位置。

    静默退出），AstrBot 这边还活着、还在往 6199 发。只在内存里挂，重启一次
    就全丢；落盘才能在协议端回来之后补上，也让"她说过什么"不凭空缺一段。

"""
        try:
            d = Path(get_astrbot_plugin_data_path()) / STATE_DIR_NAME
            d.mkdir(parents=True, exist_ok=True)
            return d / "outbox.json"
        except Exception:  # noqa: BLE001 - 落盘不可用就退化成不补发
            return None

    def _outbox_load(self) -> list:
        p = self._outbox_file()
        if not p or not p.exists():
            return []
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            return data if isinstance(data, list) else []
        except Exception:  # noqa: BLE001 - 文件坏了就当空队列
            return []

    def _outbox_save(self, items) -> None:
        p = self._outbox_file()
        if not p:
            return
        try:
            tmp = p.with_suffix(".tmp")
            tmp.write_text(json.dumps(items, ensure_ascii=False, indent=1), encoding="utf-8")
            os.replace(tmp, p)
        except Exception as e:  # noqa: BLE001 - 落盘失败不能拖垮发送路径
            logger.warning(f"[识海行为] 补发队列落盘失败: {type(e).__name__} {e}")

    def _outbox_push(self, item: Dict[str, Any]) -> None:
        """把没发出去的一条主动内容记下来，等协议端回来补发。
"""
        try:
            items = self._outbox_load()
            item.setdefault("ts", time.time())
            items.append(item)
            items = items[-20:]
            self._outbox_save(items)
            logger.info("[识海行为] 主动内容没发出去，已进补发队列（kind=%s，队列 %d 条）",
                        item.get("kind"), len(items))
        except Exception as e:  # noqa: BLE001 - 入队失败不能反过来把流程打断
            logger.warning(f"[识海行为] 入补发队列失败: {type(e).__name__} {e}")

    def _worth_replay(self) -> bool:
        """这次发送失败值不值得补发：超时但可能已落地的不补，避免发两遍。
"""
        err = str(getattr(self.sender, "last_send_error", "") or "").lower()
        if not err:
            return True
        return not ("timed out" in err or "retcode=100" in err)

    async def _flush_outbox(self) -> None:
        """看门狗每轮先试一次补发：发成功一条就去掉一条，失败就整队留着。
"""
        items = self._outbox_load()
        if not items:
            return
        now = time.time()
        attempt_at = float(getattr(self, "_outbox_attempt_at", 0.0) or 0.0)
        if now - attempt_at < 60.0:
            return  # 协议端没起来时每 20 秒硬撞一次没意义，一分钟一次够了
        self._outbox_attempt_at = now
        expired = [i for i in items if now - float(i.get("ts", 0) or 0) > self.OUTBOX_TTL]
        fresh = [i for i in items if now - float(i.get("ts", 0) or 0) <= self.OUTBOX_TTL]
        if expired:
            logger.info("[识海行为] 补发队列丢弃 %d 条过期主动消息（超过 %d 分钟）",
                        len(expired), int(self.OUTBOX_TTL // 60))
        keep = []
        for idx, it in enumerate(fresh):
            kind = str(it.get("kind", "text") or "text")
            ok = False
            try:
                if kind == "image":
                    path = str(it.get("media", "") or "")
                    if not path or not Path(path).exists():
                        logger.info("[识海行为] 补发的图已不在盘上，丢弃：%s", path)
                        continue
                    ok = await self.sender.send_image(path, str(it.get("caption", "") or ""))
                elif kind == "record":
                    path = str(it.get("media", "") or "")
                    if not path or not Path(path).exists():
                        logger.info("[识海行为] 补发的音频已不在盘上，丢弃：%s", path)
                        continue
                    ok = await self.sender.send_record(
                        path, name=str(it.get("name", "") or ""),
                        as_record=bool(self.config.get("send_as_record", False)))
                else:
                    body = str(it.get("text", "") or "")
                    if not body:
                        continue
                    ok = await self.sender.send(body)
            except Exception as e:  # noqa: BLE001 - 补发失败不能让看门狗崩
                logger.warning(f"[识海行为] 补发送异常: {type(e).__name__} {e}")
                ok = False
            if not ok:
                # 还是不通：这一条和它后面还没试的全部留到下一轮，别连撞，

                keep.extend(fresh[idx:])
                break
            line = str(it.get("remember", "") or it.get("text", "") or "")
            if line:
                try:
                    await self._remember_self_line(self.sender.target, line, tag="补发")
                except Exception:  # noqa: BLE001 - 入史失败不影响补发本身
                    pass
            logger.info("[识海行为] 补发成功（kind=%s，迟 %d 秒）",
                        kind, int(now - float(it.get("ts", 0) or 0)))
        self._outbox_save(keep)


    def _reconnect_state_file(self) -> Optional[Path]:
        try:
            d = Path(get_astrbot_plugin_data_path()) / STATE_DIR_NAME
            d.mkdir(parents=True, exist_ok=True)
            return d / reconnect_mod.STATE_FILE
        except Exception:  # noqa: BLE001 - 落盘不可用就退化成不开口
            return None

    def _qq_target(self) -> str:
        """QQ 私聊的投递地址：重连补偿必须发到 QQ，不走主通道。
"""
        return f"{self.platform_id}:FriendMessage:{self.owner_qid}"

    def _snowluma_log_dir(self) -> Optional[Path]:
        """SnowLuma 运行日志目录（仓库 logs/），收信健康判据从这里读。

    插件只知道自己的 data 目录，仓库根在它上一层：先按 data 的父目录找
    `logs`，退一步再找 data 下的 `logs`；都没有就返回 None，探针退回只看 WS。

"""
        try:
            base = Path(get_astrbot_plugin_data_path())
        except Exception:  # noqa: BLE001
            return None
        for cand in (base.parent / "logs", base / "logs"):
            try:
                if cand.is_dir():
                    return cand
            except Exception:  # noqa: BLE001
                continue
        return None

    async def _check_reconnect_greet(self, state: Dict[str, Any]) -> None:
        """协议端断而复通、且已 12h 没出话时，结合情境主动开口一次。

    为什么不用"发一条试一下"当探针：断线时 call_action 会抛
    ApiNotAvailable，等于每次心跳都往墙上撞一次。这里直接读 aiocqhttp
    反向 WS 的连接登记表，纯本地判断，不产生任何 API 流量。

"""
        path = self._reconnect_state_file()
        st = reconnect_mod.load(path)
        now = time.time()
        if now - float(st.get("probed_at", 0) or 0) < reconnect_mod.PROBE_EVERY:
            return
        up = reconnect_mod.link_state(self.platform_client(),
                                      self._snowluma_log_dir())
        if up is None:
            return  # 判不了就别猜：宁可这轮不说
        st["probed_at"] = now
        prev = st.get("down")
        st["down"] = (not up)
        # 冷启动的第一次探测只登记基线；只在"上一次不通、这一次通了"才认重连
        if prev is None or not up or not prev:
            reconnect_mod.save(path, st)
            return
        if reconnect_mod.in_quiet(now):
            logger.info("[识海行为] QQ 重连了，但现在是夜间，先不出声")
            reconnect_mod.save(path, st)
            return
        if now - float(st.get("greeted_at", 0) or 0) < reconnect_mod.COOLDOWN:
            reconnect_mod.save(path, st)
            return
        try:
            # budget 两个参数都是必需的；surface 只影响"今天沉默几次"，
            # since_last_speak 是全账本口径，跟 surface 无关。
            gap = float(will_mod.budget(surface="reactive", is_group=False)
                        ["since_last_speak"])
        except Exception as e:  # noqa: BLE001 - 账本读不出就按"很久没说话"处理
            logger.warning("[识海行为] 取沉默时长失败，按很久处理: %s %s",
                           type(e).__name__, e)
            gap = 1e9


        # reconnect_greet 的 gap_h 就是这么写成 31 年的，之后所有"多久没说话"
        # 的推断都跟着偏。哨兵出现时退回逐字归档里的真实末条，取不到就按
        # 刚好够门槛处理，并把来源标成 unknown，绝不再编一个数字。
        gap_src = "ledger"
        if gap >= 1e8:
            gap_src = "transcript"
            try:
                store = getattr(self, "_transcript", None)
                tail = self._qq_target().split(":", 1)[-1]
                rows = ([r for r in store.get_range(now - 720 * 3600, now)
                         if str(r.get("origin", "")).endswith(tail)]
                        if store is not None else [])
                if rows:
                    gap = max(0.0, now - float(rows[-1].get("ts") or now))
                else:
                    gap = reconnect_mod.GAP_HOURS * 3600
                    gap_src = "unknown"
            except Exception as e:  # noqa: BLE001
                logger.debug(f"[识海行为] 沉默时长回退失败: {type(e).__name__} {e}")
                gap = reconnect_mod.GAP_HOURS * 3600
                gap_src = "unknown"
        if gap < reconnect_mod.GAP_HOURS * 3600:
            logger.info("[识海行为] QQ 重连了，但 %.1f 小时前刚说过话，不用补口",
                        gap / 3600)
            reconnect_mod.save(path, st)
            return
        if await self._reconnect_speak(state, gap, now, gap_src=gap_src):
            st["greeted_at"] = time.time()
        reconnect_mod.save(path, st)

    async def _reconnect_speak(self, state: Dict[str, Any], gap_sec: float,
                               now_ts: float, gap_src: str = "ledger") -> bool:
        """生成并投递那一句"续上"的话。返回是否真的发出去了。
"""
        target = self._qq_target()
        rows: list = []
        try:
            store = getattr(self, "_transcript", None)
            if store is not None:
                tail = target.split(":", 1)[-1]
                rows = [r for r in store.get_range(now_ts - 48 * 3600, now_ts)
                        if str(r.get("origin", "")).endswith(tail)][-4:]
        except Exception as e:  # noqa: BLE001 - 取不到就只说"没留下话"
            logger.debug(f"[识海行为] 重连开口取对话失败: {type(e).__name__} {e}")
            rows = []
        action = {"id": "reconnect_greet", "label": "重连后开口",
                  "kind": "text", "category": "text", "needs": "",
                  "intent_type": "主动关心"}
        anchor = {"kind": "reconnect", "node": "",
                  "content": f"QQ 断了约 {gap_sec / 3600:.1f} 小时"}
        task = reconnect_mod.build_task(gap_sec, now_ts, rows)
        try:
            text = await self._generate(action, anchor, state, None, task=task)
        except Exception as e:  # noqa: BLE001
            logger.warning(f"[识海行为] 重连开口生成失败: {type(e).__name__} {e}")
            return False
        if not text:
            return False
        if will_mod.silent_only(text):
            self.emit("reconnect_greet", "", False, why="重连后不想开口",
                      kind="silence", origin=target,
                      decision_extra={"from": "reconnect",
                                      "gap_src": gap_src})
            logger.info("[识海行为] QQ 重连，她这次选择不出声")
            return False
        text = will_mod.strip_sentinel(text)
        if len(text) > self.gen_max_len * 2:
            text = text[: self.gen_max_len * 2]
        ok = False
        try:
            ok = await self.sender.send(text, target=target)
        except Exception as e:  # noqa: BLE001
            logger.warning(f"[识海行为] 重连开口投递异常: {type(e).__name__} {e}")
        if not ok:
            if self._worth_replay():
                self._outbox_push({"kind": "text", "text": text, "remember": text})
            self.emit("reconnect_greet", text, False, why="重连开口投递失败",
                      origin=target, decision_extra={"gap_src": gap_src,
                                                     "gap_h": round(gap_sec / 3600, 1)})
            return False
        try:
            await self._remember_self_line(target, text, tag="重连开口")
        except Exception:  # noqa: BLE001 - 入史失败不影响已经发出去的话
            pass

        # 免得下次又把哨兵值当"断了 31 年"读。
        self.emit("reconnect_greet", text, True, why="reconnect_greet",
                  origin=target, kind="text", anchor=f"断了约 {gap_sec / 3600:.1f} 小时",
                  decision_extra={"gap_h": round(gap_sec / 3600, 1),
                                  "gap_src": gap_src})
        logger.info("[识海行为] QQ 断开约 %.1f 小时后主动开口（%s）：%s",
                    gap_sec / 3600, gap_src, text[:40])
        return True

    async def _keep_partial_reply(self, key: str, old_event: AstrMessageEvent) -> None:
        """打断前抢救旧回复已经生成的那半截文本。

    只补用户消息是不够的：她被打断时已经想好/说出了一部分，若这部分不落
    盘，下一轮她会以为自己"没说过"，用户则会觉得她"刚说的话不认账"。

"""
        try:
            from .dafeiyu_core import sanitize_meta_lines
            joined = sanitize_meta_lines(
                strip_stage_directives(self._result_text(old_event) or ""))
            if not joined:
                return
            await self._append_history(key, "assistant",
                                       f"（说到一半被打断）{joined[:400]}")
        except Exception as e:  # noqa: BLE001 - 抢救失败不影响打断
            logger.warning(f"[识海行为] 半截回复补写失败: {type(e).__name__} {e}")

    def _focus_file(self, key: str) -> Optional[Path]:
        """焦点落盘路径：重启后「她是谁」还能对上号（进程重启会丢内存态）。
"""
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
        """从用户这句话里抽出"当前焦点对象"，供下一轮的「她/他」绑定。
"""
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
            # 补记对所有会话都做，不按 owner 区分：语音出口的正文被换成 Record 后
            # 框架不落库，只补 owner 会让非 owner 会话的 assistant 轮整段丢失——
            # ctx_msgs 停止增长，她下一轮不知道自己刚说过什么。
            # 补记的语义是"按实际发出的 chain 记一条 assistant 轮"，对每个会话都成立。
            voices = list(event.get_extra("_shihai_voice_text") or [])
            if voices:
                event.set_extra("_shihai_voice_text", [])
                for line in voices:
                    await self._remember_self_line(key, line)
                    await self._archive_transcript(event, key, line, kind="voice")
                    self.emit("reply", str(line), True, why="语音出口",
                              surface="reactive", kind="voice",
                              sender=sender, origin=key)
                return
            text = self._result_text(event)
            if text:
                await self._remember_self_line(key, text, tag="")
                await self._archive_transcript(event, key, text, kind="text")


                try:
                    from .modules import douyin_idea as idea_mod
                    idea_mod.note_from_line(text, source="chat")
                except Exception:  # noqa: BLE001 - 记账失败不能拦回复
                    pass
            # 审计：输入侧快照（passive 挂载 / proactive 直接写）+ 这一轮真正说出的话。
            # 被动回复也走 emit：decisions 里"说过"的那一行和 audit 里的正文
            # 由同一处写，两本账不会再一边有一边没有。
            _au = dict(event.get_extra("_shihai_audit") or {})
            _au["session"] = key[:40]
            self.emit("reply", str(text or ""), bool(text), why="被动回复",
                      surface="reactive", kind="text", sender=sender, origin=key,
                      extra=_au, decision_extra={"chars": len(str(text or ""))})
            event.set_extra("_shihai_audit", {})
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
        """把分泡拆出的后续气泡发到当前会话（私聊或群），并逐条补记归档。

    desk_bridge 注入的那条（手机/桌宠）例外：它的会话 origin 就是 QQ 私聊，
    直接 context.send_message 会把第 2、3 条发进 QQ。这类事件改走回传地址，
    第 2、3 条也回到手机上。

"""
        info = getattr(event, "_desk_bridge", None)
        reply_url = ""
        if isinstance(info, dict):
            reply_url = str(info.get("reply_url") or "")
        for bubble in bubbles:
            body = strip_stage_directives(str(bubble or "")).strip()
            if not body:
                continue
            await asyncio.sleep(random.uniform(0.8, 1.5))
            try:
                if reply_url:
                    ok = await asyncio.to_thread(
                        self._post_desk_text, reply_url, body)
                else:
                    ok = await self.context.send_message(
                        key, MessageChain(chain=[Plain(text=body)]))
                if ok is False:
                    logger.warning("[bubble] 补发气泡被拒（ok=False），该气泡未送达 | len=%d", len(body))
                    continue
                await self._remember_self_line(key, body, tag="")
                await self._archive_transcript(event, key, body, kind="text")
            except Exception as e:  # noqa: BLE001 - 单条补发失败不影响其余
                logger.warning(f"[bubble] 补发气泡失败: {type(e).__name__} {e}")

    @staticmethod
    def _post_desk_text(reply_url: str, text: str) -> bool:
        """把一条气泡送回手机（/api/desk_reply?id=…，带 extra 标记只进历史）。
"""
        try:
            data = json.dumps({"text": text, "mood": None, "extra": True},
                              ensure_ascii=False).encode("utf-8")
            req = urllib.request.Request(
                reply_url, data=data, method="POST",
                headers={"Content-Type": "application/json; charset=utf-8"})
            with urllib.request.urlopen(req, timeout=8) as resp:
                return 200 <= resp.status < 300
        except Exception as e:  # noqa: BLE001
            logger.warning(f"[bubble] 回传手机失败: {type(e).__name__} {e}")
            return False

    @filter.on_waiting_llm_request()
    async def interrupt_stale_reply(self, event: AstrMessageEvent):
        """同一会话来了新消息时，先取消上一条还没发完的回复。

    框架在调用 LLM 前会按 unified_msg_origin 加会话锁；旧回复从生成到
    分段发送结束都占着这把锁。不主动打断，新消息只能排在锁外等旧回复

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


    # （[recall-diag] 长期挂零），这不是懒，是模型不觉得自己在忘事，只会用

    # 窗口从 12 条拉到 30 条，让"他说过什么"摆在她眼前。
    _RECALL_CUES = (
        "你还记得", "你记得", "记不记得", "还记得", "记得我吗", "记得我是谁",
        "上次", "上回", "之前", "以前", "那天", "当时", "我们聊过", "聊过什么",
        "我说过", "你答应", "我跟你说过", "你跟我说过", "还记得不",
    )

    def _tool_gateway_selfcheck(self, tag: str = "") -> None:
        """工具网关自检（实现收口在 modules/tool_gateway.py）。

    init 时跑一次，全部插件加载完由 on_astrbot_loaded 再跑一次——
    第一版只在 init 跑，后来才载入的 phone_control、web_search* 会被误报。

"""
        try:
            from .modules import tool_gateway as _tg
            _tg.selfcheck(self, tag, logger)
        except Exception as e:  # noqa: BLE001 - 自检不许挡住启动
            logger.warning("[工具网关] 自检转发失败(%s): %s %s", tag, type(e).__name__, e)


    def _will_ctx(self, event) -> Dict[str, Any]:
        """这一轮的场景事实：谁发的、群里还是私聊、有没有点她的名。

    闸门只用这几项判"能不能沉默"，不掺情绪、不替她算愿不愿意。

"""
        origin = str(getattr(event, "unified_msg_origin", "") or "")
        try:
            sender = str(event.get_sender_id() or "")
        except Exception:  # noqa: BLE001
            sender = ""
        at_me = False
        try:
            for c in (getattr(getattr(event, "message_obj", None), "message", []) or []):
                if (c.__class__.__name__ == "At"
                        and str(getattr(c, "qq", "")) == str(self.bot_qid)):
                    at_me = True
                    break
        except Exception:  # noqa: BLE001 - 拿不到消息体就当没点名
            at_me = False
        return {"origin": origin, "sender": sender,
                "is_group": "GroupMessage" in origin,
                "sender_is_owner": bool(sender) and sender == str(self.owner_qid),
                "at_me": at_me, "forced_kind": ""}

    def _book_block(self, surface: str = "reactive") -> str:
        """只拼上下文，不发消息、不替她定内容；本子坏了也不许拦住这一轮出话。
"""
        try:
            return book_mod.render_block(surface=surface)
        except Exception as e:  # noqa: BLE001
            logger.debug(f"[book] 提示块拼接失败: {type(e).__name__} {e}")
            return ""

    @filter.on_decorating_result()
    async def honor_self_hold(self, event: AstrMessageEvent):
        """她把「这一轮不说」表达出来后，真的不发。

    AstrBot 在 hook 之后会重新取 result，`result is None or not result.chain`
    就直接跳过后续装饰与发送（ResultDecorateStage.process:174-177），
    所以清空 chain 是可靠的静默手段。放在最前面：一旦沉默，后面的
    拆泡、挂引用、补发队列都不用跑了。

"""
        try:
            info = will_mod.honor_hold(event)
            if info.get("held"):
                logger.info("[will] 这一轮她说不出（%s）：%s",
                            info.get("from"), info.get("why") or "没写理由")
        except Exception as e:  # noqa: BLE001 - 拦截失败不能反过来把消息吞掉
            logger.warning(f"[will] 静默拦截失败: {type(e).__name__} {e}")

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
    async def phone_claim_guard(self, event: AstrMessageEvent):
        """她说「闹钟定好了」时，先核对手机那边是不是真有一张回执。

    实际一次 phone_control 都没调，第二天自然没响 —— 光靠提示词管不住。

"""
        try:
            result = event.get_result()
            chain = getattr(result, "chain", None) if result is not None else None
            if not chain:
                return
            text = self._result_text(event)
            claim = phone_mod.find_claim(text)
            if not claim:
                return
            ok, detail = await asyncio.to_thread(phone_mod.ensure, claim)
            if ok:
                logger.info("[手机守卫] 她说的闹钟已落实：%s（%s）",
                            claim.get("sentence", "")[:30], detail[:40])
                return
            fixed = phone_mod.defuse(text, detail)
            plain_idx = [i for i, c in enumerate(chain)
                         if c.__class__.__name__ == "Plain"]
            if not plain_idx:
                return
            chain[plain_idx[0]].text = fixed
            for i in reversed(plain_idx[1:]):
                chain.pop(i)
            logger.warning("[手机守卫] 闹钟没落地，已改写为实话：%s｜%s",
                           claim.get("sentence", "")[:30], detail[:80])
        except Exception as e:  # noqa: BLE001 - 守卫失败不能把这条回复弄丢
            logger.warning(f"[手机守卫] 核对失败: {type(e).__name__} {e}")

    @filter.on_decorating_result()
    async def draw_claim_guard(self, event: AstrMessageEvent):
        """她说「画好了」时，先看画图产出里是不是真有这张。

        一张不存在的画，描述得越细越像谎话。没有真图就把那句删掉；
        说了「我现在画一张」的，当场画出来——承诺得兑现，不能只留在嘴上。
        """
        try:
            result = event.get_result()
            chain = getattr(result, "chain", None) if result is not None else None
            if not chain:
                return
            text = self._result_text(event)
            if not text or "画" not in text:
                return
            future = drawtruth_mod.claims_future(text)
            if future:
                # 画图要几十秒，不能卡住这条回复；先把话说出去，图随后到。
                asyncio.create_task(self._draw_now(future))
            if drawtruth_mod.done_within(text):
                return
            fixed, removed = drawtruth_mod.strip_done(text)
            if not removed:
                return
            if not fixed.strip():
                fixed = "刚才说画了是顺嘴——其实还没动笔，等我真画好再给你看。"
            plain_idx = [i for i, c in enumerate(chain)
                         if c.__class__.__name__ == "Plain"]
            if not plain_idx:
                return
            chain[plain_idx[0]].text = fixed
            for i in reversed(plain_idx[1:]):
                chain.pop(i)
            logger.warning("[画图守卫] 她说的画没有对应产物，已删掉那 %d 句：%s",
                           removed, fixed[:40])
            self._write_audit({"action": "draw_claim_strip", "path": "passive",
                               "removed": removed, "text": fixed[:120]})
        except Exception as e:  # noqa: BLE001 - 守卫失败不能把这条回复弄丢
            logger.warning(f"[画图守卫] 核对失败: {type(e).__name__} {e}")

    @filter.on_decorating_result()
    async def split_result_bubbles(self, event: AstrMessageEvent):
        """把 LLM 回复拆成短气泡：chain 保留第一个，其余存 extra，发送后补发。

    短回复（无换行且不超长）保持一个气泡，不硬切；主动消息走 ProactiveSender，
    不经过这里。
"""
        # 手机/桌宠注入的那条消息（desk_bridge）不分泡：拆出来的第 2、3 条是
        # _send_extra_bubbles 用 context.send_message 按 unified_msg_origin 直发的，
        # 那条 origin 就是 QQ 私聊，desk_bridge 的静默只拦被装饰的那一条 chain，
        # 拦不到补发 —— 用户看到的就是「聊到一半她跑去 QQ 说了后半句」。
        # 整段交给 desk_bridge 一次回传，手机才收得全。
        if getattr(event, "_desk_bridge", None):
            return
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

                event.set_extra("_shihai_tone_lead", lead)
            # 正文里可能还散着标注（尤其她自己写成独立一行那种），先剥干净再拆
            full = strip_stage_directives(full)
            bubbles = [x for x in
                       (strip_stage_directives(b) for b in split_bubbles(full))
                       if x.strip()]
            # 兜底：拆出太多条 / 整段太长，说明她已经不是"分节奏"而是在写小作文。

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

                    raw = ""
                    try:
                        mo = getattr(event, "message_obj", None)
                        raw = str(getattr(mo, "raw_message", None)
                                  or getattr(mo, "message", None) or "")[:200]
                    except Exception:  # noqa: BLE001
                        raw = "?"
                    logger.info("[inbox] 空文本事件 sender=%s comps=%s raw=%s（不进 LLM）",
                                sender, ",".join(comps) or "-", raw or "-")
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
        """取 n 字连续片段。用于群聊话题判断（_grams4 是 4 字版，别处去重在用）。
"""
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
        """群消息里有没有在喊她。命中就返回那个词，没命中返回空串。
"""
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

            # 说她的名字，她该听得见——不需要 @，也不该被字面重合卡住。
            # 除了字面重合，_ambient_name_hit 还认指代与问法：
            # 「小满怎么看」这类前面没出现过名字的句子也算点名。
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
    def _is_owner_private_chat(self, event: AstrMessageEvent) -> bool:
        """任务回执与任务工具只认主人的私聊。

    随口一句「确认」「行」也会被当作任务回执执行排期。这里补上私聊判断。

"""
        try:
            return bool(self.owner_qid
                        and event.is_private_chat()
                        and str(event.get_sender_id() or "") == str(self.owner_qid))
        except Exception:  # noqa: BLE001 - 事件对象缺方法时按不安全处理
            return False

    @filter.event_message_type(filter.EventMessageType.ALL)
    async def task_observe(self, event: AstrMessageEvent):
        """只认鑫鑫在私聊里对任务卡的明确回执，不抢普通聊天。
"""
        try:
            if not self._is_owner_private_chat(event):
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

    @filter.on_llm_tool_respond()
    async def _sh_tool_gate(self, event: AstrMessageEvent, tool, tool_args, tool_result):
        """工具返回值统一出口：进上下文前过同一道闸。
"""
        try:
            from .exit_gate import gate_tool_result

            n = gate_tool_result(tool_result)
            if n:
                logger.debug("[exit-gate] 工具 %s 返回洗净 %d 段",
                             getattr(tool, "name", "?"), n)
        except Exception as exc:  # noqa: BLE001 - 闸门坏了也不能拦住回复
            logger.warning("[exit-gate] 工具返回净化失败：%s", exc)

    @filter.on_llm_request()
    async def inject_intent(self, event: AstrMessageEvent, req: ProviderRequest):
        try:
            sender = str(event.get_sender_id() or "")
            if sender and sender == self.bot_qid:
                return
            # 通道：先登记这条从哪来，再把"你这条从哪来"写进 system。
            # 不写这一句，她一律按 QQ 私聊的语境回话——网页来的也当成手机 QQ。
            # 每轮只在同通道内稳定（前缀缓存不受影响），跨通道本来就不该复用。
            try:
                _chan_line = self.channels.source_line(event)
                self.channels.record(event)
                if _chan_line:
                    req.system_prompt = (str(req.system_prompt or "")
                                         + "\n\n" + _chan_line)
            except Exception as e:  # noqa: BLE001 - 通道登记失败不能拦回复
                logger.warning(f"[channel] 登记失败: {type(e).__name__} {e}")

            # 不放的话，他说"发吧"这一轮她能看到的只有那三个字，只能现编一条新的。
            try:
                from .modules import douyin_idea as idea_mod
                _ib = idea_mod.idea_block()
                if _ib:
                    req.system_prompt = str(req.system_prompt or "") + _ib
            except Exception as e:  # noqa: BLE001 - 台账读不到不能拦回复
                logger.warning(f"[douyin_idea] 待批念头注入失败: {type(e).__name__} {e}")

            # 抖音长文草稿：只在鑫鑫本人私聊明确确认/放弃时处理，群里一个“发”字不触发。
            try:
                from .modules import douyin_longform as longform_mod
                _lf_origin = str(getattr(event, "unified_msg_origin", "") or "")
                _owner_private = (
                    str(sender) == str(self.owner_qid)
                    and "GroupMessage" not in _lf_origin
                )
                if _owner_private:
                    _user_text = str(getattr(event, "message_str", "") or "")
                    _lb = longform_mod.request_block(_user_text)
                    if not _lb:
                        _lb = longform_mod.discard_block(_user_text)
                    if _lb:
                        req.system_prompt = str(req.system_prompt or "") + _lb
            except Exception as e:  # noqa: BLE001 - 草稿注入失败不能拦回复
                logger.warning(f"[douyin_longform] 长文草稿注入失败: {type(e).__name__} {e}")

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
                    _stamp = ""            # 最近一条 user 的〔月-日 时:分〕
                    for _m in _ctxs:
                        if not isinstance(_m, dict):
                            _clean.append(_m)
                            continue
                        _role = str(_m.get("role") or "")
                        _c = _m.get("content")

                        # 对话的才进上下文」）。查一次抖音热榜，原始 JSON 3 万字符会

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
                                # HISTORY_SA历史里她自己写进正文的〔时间戳〕
                                # 和（内心独白）一并剥掉——她原本是照着这条历史学的。
                                try:
                                    from .dafeiyu_core import (
                                        sanitize_meta_lines as _san_a)
                                    _tsan = _san_a(_t)
                                except Exception:  # noqa: BLE001
                                    _tsan = _t
                                if _tsan != _t:
                                    _w_before += len(_t) - len(_tsan)
                                    _hit += 1
                                _t = _tsan if _tsan.strip() else "……"
                            # [time-anchor2] 每条消息开头摆一个〔月-日 时:分〕：
                            # user 的从末尾搬过来，assistant 的用最近一条 user 的戳补。
                            # HISTORY_SA只给 user 行摆时间锚。

                            # "说话先报时间"，她就照着写进正文。
                            if _role == "user":
                                _t3, _st3 = _with_stamp(_t, "")
                                if len(_t3) < len(_t):
                                    _w_before += len(_t) - len(_t3)
                                    _hit += 1
                                _t = _t3
                                if _role == "user" and _st3:
                                    _stamp = _st3
                            if _t != _c:
                                _m = {**_m, "content": _t}
                        elif isinstance(_c, list):
                            # 块列表形态：AstrBot 常把 <system_reminder> 单独塞进一个 block，
                            # 单独剥完这个 block 就空了。所以这里分块清洗时不设"非空"门槛，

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
                                        try:  # HISTORY_SANITIZE_V1
                                            from .dafeiyu_core import (
                                                sanitize_meta_lines as _san_b)
                                            _tsan = _san_b(_t)
                                        except Exception:  # noqa: BLE001
                                            _tsan = _t
                                        if _tsan != _t:
                                            _w_part += len(_t) - len(_tsan)
                                        _t = _tsan
                                    # [time-anchor2] 块列表形态：只给第一条文本块
                                    # 摆戳（一条消息一个时间，别每个块都挂一遍）。
                                    if _role == "user" and not _nb:
                                        _t5, _st5 = _with_stamp(_t, "")
                                        if _t5 != _t:
                                            _b = {**_b, "text": _t5}
                                            _t = _t5
                                            if _role == "user" and _st5:
                                                _stamp = _st5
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
                    # 阶梯裁剪：一次砍到 CTX_TRIM_TO，而不是每轮滚 1 条（见上方常量注释）。
                    _ctxs = _ctxs[-CTX_TRIM_TO:]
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
                                        (f"（从 {_trimmed_from} 条截到 {CTX_TRIM_TO} 条）" if _trimmed_from else ""))
            except Exception as e:  # noqa: BLE001 - 窗口裁剪失败不能打断对话
                logger.warning(f"[ctx-window] 裁剪失败: {type(e).__name__} {e}")
            # 取消承诺直通：已在 memory_observe 里撤完，这里只回一句短的，不调长 prompt
            cancel_reply = event.get_extra("_shihai_cancel_reply")
            if cancel_reply:
                req.prompt = f"用户刚取消了一条提醒，你只需要回复一句：{cancel_reply}。不要多说。"
                return

            # 不是把两句话合并成一句。平时不压，该说两句就说两句。
            # [static-prefix] 时间注入：从 system 挪到本轮 user 消息尾部

            # 1024-token 块匹配前缀，第二块起全废 —— 命中从 78% 掉到 13%。
            # 拼在 prompt 里，下面 _TIME_INJECT_RE 会在下一轮把它连同后面的

            try:
                _p0 = str(getattr(req, "prompt", "") or "")
                if "（现在是 " not in _p0:
                    _wd_i = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")[
                        datetime.now().weekday()]

                    # "那时"，历史里每条消息都是裸文本，昨晚那句"马上睡"和此刻说的


                    # _TIME_INJECT_RE 只从"（现在是"剥到串尾，这行会留在历史里，
                    # 而且写入后一字不改（不重算相对时间）—— 前缀缓存照样命中。
                    req.prompt = (_p0.rstrip()
                                  + "\n〔" + time.strftime("%m-%d %H:%M") + "〕"
                                  + "\n（现在是 " + time.strftime("%Y-%m-%d %H:%M ") + _wd_i + "）")
            except Exception:  # noqa: BLE001 - 时间注入失败不能打断对话
                pass
            if bool(getattr(event, "_shihai_terse", False)):
                # 拼进 prompt 而不是 system：模型照样看得到，历史下一轮会被剥掉，
                # system 长度也不会因此每轮变一次。
                req.prompt = (str(getattr(req, "prompt", "") or "")
                              + "\n【这一轮只回一句】20 字以内，"
                                "别反问、别展开、别分点。")

            # 人格文本里没有任何长度约束，她默认把话讲全，所以这里把上限压死。
            # 两条硬约束：一次只说一件事；只用自己的口吻，不替对方配台词。

            req.system_prompt = (str(req.system_prompt or "")
                                 + "\n\n【话怎么说】最多讲三件事，每件说成一句完整的话。"
                                   "手上有好几件时先讲最要紧的那件，说完就停，"
                                   "剩下的等他问、或者下一条再说。别用一大段话证明自己、解释自己，"
                                   "也别为了显得短就把一句完整的话拆成两条发。"
                                   "聊天里只有你一个人在说话：不要写「用户：」「对方：」这类"
                                   "替别人配台词的格式，也不要自己编一句对方说的话再接话——"
                                   "那不是聊天，是剧本。")
            # 记忆注入不能依赖 Mixin 的 @filter 是否被框架收集到；主流程显式调一次，
            # memory_inject 内部有 _memory_injected 幂等保护，重复调用不会拼两遍。
            try:
                await self.memory_inject(event, req)
            except Exception as e:  # noqa: BLE001 - 记忆失败不能打断对话
                logger.warning(f"[识海行为] 记忆注入调用失败: {type(e).__name__} {e}")

            # 记忆条目注进来是裸内容，不标谁说的、在哪说的，两条一撞就并成一件；
            # 所以这里压两条硬约束：不许自己拼，看不懂就问。

            req.system_prompt = (str(req.system_prompt or "")
                                 + "\n\n【材料怎么用】下面给的材料是不同时间、不同人、"
                                   "不同场合的事，每条都要分清是谁说的、在群里还是私聊、跟谁说的；"
                                   "两个人的事不能拼成一件，群聊内容不能当成私聊，"
                                   "私聊的内容也不能当成群聊；分不清就先按原样分别说，"
                                   "别自己圆成一段完整的叙述。"
                                   "执行上的决定你自己定——发不发、发哪个群、什么口吻，"
                                   "都由你按登记表挑；挑不出来就照清单重挑一遍，"
                                   "不要为了保险把这种执行细节丢回来问他。"
                                   "只有三种事必须问他：要花钱、要账号或验证码、"
                                   "要说到别人的隐私。"
                                   "看到你弄不明白的东西——不认识的说法、看不懂的梗、"
                                   "猜不出前因后果的事——直接问鑫鑫，并指到具体那一处"
                                   "（「XX 是什么意思」「哪一句对不上什么」），"
                                   "别编一个解释圆过去，也别笼统说「我不太懂」。")

            # 她说过「今早画了窗边那片光」「画成了」，可画图产出目录里最后一张
            # 还是三天前的——描述一幅不存在的画，是当场就能被戳穿的编造。
            # 这一块把真画过的清单摊开，并给两条硬约束：没画过不许说画过；
            # 真想画就直接调用画图工具发出去，别只在嘴上说「我现在画一张」。
            try:
                _draw_facts = drawtruth_mod.fact_block().strip()
            except Exception as e:  # noqa: BLE001 - 清单取不到就不加，别挡住回话
                logger.debug(f"[画图守卫] 事实块取不到: {type(e).__name__} {e}")
                _draw_facts = ""
            req.system_prompt = (str(req.system_prompt or "")
                                 + "\n\n【画】" + _draw_facts
                                 + "\n没画过的画不许说画过，也不许描写它的细节"
                                   "（笔触、光、留白、笔抖没抖）；被问起就说没有。"
                                   "真想画就直接调用画图工具，把图发出来再说话；"
                                   "不调用工具就不许说「我现在画一张」——说了就得有图。")

            # 这里给判据——怎么把历史里的时间当回事。这两条必须成对出现，
            # 只加时间戳不加规则，她照样会把旧事说成正在发生。
            # 常量，写死在 system，不会每轮变长（前缀缓存不受影响）。
            req.system_prompt = (str(req.system_prompt or "")
                                 + "\n\n【时间】每条消息开头的〔月-日 时:分〕"
                                   "是那句话发生的时间；只有你眼下这条消息末尾的"
                                   "「现在是」是此刻。两者差得远，就说明那是过去的事。"
                                   "开口前先做一件事：看清这条消息的时间，和你正要提起的"
                                   "那件事各自是什么时候——先定时间，再决定说不说、用什么口吻说。"
                                   "昨天、前天说过的话不要说成刚刚说的；已经做完的事"
                                   "（考完的试、值完的班、睡过的觉）不要再按「还在进行」讲，"
                                   "也不要给自己编一个「我正在考场外等你」这种当下场景。"
                                   "他追问一句就发现时间对不上，说明你第一眼没看时间。"
                                   "没有〔〕标记的消息，是你更早说过的话、"
                                   "具体是几点已经记不清了——别把它当成刚刚才发生，"
                                   "也别替它编一个当下的场景。"
                                   "拿不准隔了多久，就按〔〕里的时间算，别自己改口。")

            # 对话写成剧本，观众会当成你真说过那句。历史里有过这种样本就会自我强化。

            # 当成"我懂了"，然后编一段解释圆过去。这是认知茧房最隐蔽的一层——
            # 不是信息少，是"遇到不懂的东西时不去问"。
            # 要求在发现 Gap 时主动向鑫鑫提问，且必须指到具体那一处。

            # @ 她的消息一生都不进上下文，所以一被叫到就"只剩此刻这几句"。

            # 主动调 recall_transcript（[recall-diag] 挂零），只给工具等于没通道。
            try:
                _origin = str(getattr(event, "unified_msg_origin", "") or "")
                _gb = ""
                if "GroupMessage" in _origin:
                    # GROUP_她自己在群里看到的名字，先记一笔
                    self._note_group_name(event)
                    _gb = self._group_recent_block(_origin)
                elif event.is_private_chat():
                    # 鑫鑫私聊补"他待过的所有群"；群成员私聊只补"他自己在的那个群"。

                    if sender == str(self.owner_qid or ""):
                        _gids = self._owner_group_ids()
                    else:
                        _gids = self._group_ids_for(sender)
                    if _gids:
                        _gb = self._group_recent_block(
                            _origin, gids=_gids, in_private=True)
                    if _gids:
                        logger.info("[group-ctx] 私聊补群 发送者=%s 群=%s 鑫鑫=%s",
                                    sender, ",".join(_gids),
                                    sender == str(self.owner_qid or ""))

                    # 丸子说"我是汪圣康"，21:13 他问"你根据我的工作方向"时她答
                    # "可我还不清楚你做的是啥呀"，像完全不认识——因为私聊只补群

                    # topic 只存最后一句，7 分钟前的自我介绍早被覆盖。这里按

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

            # 必须放在这里 —— 下面有两处 return 会在非鑫鑫会话提前退出，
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
                    # [static-prefix] 隐私门口径随消息变，进 system 会逐轮打断前缀。
                    req.prompt = str(getattr(req, "prompt", "") or "") + "\n" + _pg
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
                        # 熟悉度每轮都可能变，放 system 等于每轮把缓存前缀重写一遍

                        # 最后一条用户消息后面，只影响这一小段。
                        req.prompt = str(req.prompt or "") + "\n\n" + _soc
            except Exception as e:  # noqa: BLE001 - 语气失败不能打断对话
                logger.warning(f"[识海行为] 社会感注入失败: {type(e).__name__} {e}")
            # E 组（自我状态分区）：非鑫鑫会话拿自己的 z_s + z_r，
            # 不含鑫鑫的 G_active / fire_pending / last_decision。
            if sender != self.owner_qid:

                # 注入自我状态，默认组直接 return。后果是群聊里的她拿不到任何"此刻
                # 状态"锚点，只能靠人设硬撑，于是群里比私聊热情得多，像换了个人。
                # 现在提升为默认行为（可用配置 selfstate_inject_default=False 关闭），
                # 注入内容仍只有情绪底色与"跟这个人多熟"，不含鑫鑫任何私事。
                if _as_bool(self.config.get("selfstate_inject_default", True), True):
                    _block = self._session_self_block(
                        sender, str(getattr(event, "unified_msg_origin", "") or ""))
                    if _block:
                        req.prompt = str(req.prompt or "") + "\n\n" + _block
                return
            # 识海 z(t)/G_active/last_decision 是鑫鑫这一条自我的状态；
            # 别人的会话只走自己的上下文与长期记忆，不能看到鑫鑫的心智内容。
            if (sender != self.owner_qid
                    and _as_bool(self.config.get("intent_owner_only"), True)):
                return
            if not _as_bool(self.config.get("mood_inject_enabled"), True):
                return

            # 待过的场面补一句。这是"刚在群里聊完、切到私聊她还记得"的实现。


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
            # 指代桥：鑫鑫说「她/他」时把当前焦点对象显式写进提示词。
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
            # 语片规则随情绪档（mode_for 依赖 e_z / urgency）变，不是死文本；
            # 放 system 会让缓存前缀每轮重写，改拼到当前消息末尾。
            req.prompt = (str(req.prompt or "") + "\n" + _utt_rule)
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

            # 内容随填格变化，属于动态块，跟上面对齐——拼在当轮消息末尾，不进 system，
            # 免得每填一次就把整段前缀缓存废掉。
            _will_block = ""
            try:
                _wc = self._will_ctx(event)
                _wj = will_mod.judge(
                    surface="reactive", is_group=_wc["is_group"],
                    sender_is_owner=_wc["sender_is_owner"],
                    at_me=_wc["at_me"], forced_kind=_wc["forced_kind"])
                _will_block = will_mod.render_block()
                if _wj["decision"] == "speak" and _wj.get("forced"):
                    _will_block += ("\n【这一轮必须回】" + str(_wj["reason"])
                                    + "。这次别沉默，正常回一句。")
                elif _wj.get("nudge"):
                    _will_block += "\n" + str(_wj["nudge"])
            except Exception as e:  # noqa: BLE001 - 意愿格坏了也不许拦住话
                _will_block = ""
                logger.debug(f"[will] 提示块拼接失败: {type(e).__name__} {e}")
            req.prompt = (str(req.prompt or "") + "\n\n"
                          + intent_mod.format(pkg)
                          + _overload_block
                          + ("\n" + extra if extra else "")
                          + focus_line
                          + watch_mod.recent_block()
                          + _will_block
                          + self._book_block("reactive"))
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
        # 关系层 z_r(o)：与引擎同频 0.5h 步长积分
        try:
            self.memory_tick_relation()
        except Exception as e:  # noqa: BLE001
            logger.warning(f"[识海行为] 关系层推进失败: {type(e).__name__} {e}")
        # 生活任务层：确定性即时通道，每轮先跑；不与念头阈值抢触发
        try:
            await self.task_engine.tick(time.time(), state)
        except Exception as e:  # noqa: BLE001 - 任务层故障不能拖垮行为层
            logger.warning(f"[识海行为] 任务层推进失败: {type(e).__name__} {e}")
        # 自主动手：无聊/好奇攒够了，自己给自己找件小事做（只留痕，默认不外发）
        try:
            await self._selfdrive.tick(state)
        except Exception as e:  # noqa: BLE001 - 自己玩失败不能拖垮行为层
            logger.warning(f"[识海行为] 自主动手推进失败: {type(e).__name__} {e}")
        # 承诺主动出口：到点的账自己冒出来（按时间被看见，不依赖相似度召回，
        # 也不与念头阈值抢触发——两者是并行通道）
        try:
            await self._remind_commitments(state)
        except Exception as e:  # noqa: BLE001 - 提醒故障不能拖垮行为层
            logger.warning(f"[识海行为] 承诺提醒推进失败: {type(e).__name__} {e}")
        # 手机欠账：说过要定闹钟、当场没连上手机的那几条，手机一回来就补上，
        # 补成了主动说一声（她不该"以为定了其实没定"）。
        try:
            await self._retry_phone_backlog()
        except Exception as e:  # noqa: BLE001 - 补闹钟失败不能拖垮心跳
            logger.warning(f"[手机守卫] 补闹钟推进失败: {type(e).__name__} {e}")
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
        # 补发：协议端回来之后，把断线期间没送出去的主动内容补上。放在念头

        try:
            await self._flush_outbox()
        except Exception as e:  # noqa: BLE001 - 补发故障不能拖垮心跳
            logger.warning(f"[识海行为] 补发推进失败: {type(e).__name__} {e}")

        # 就结合情境主动说一句，而不是等下一次念头排队。
        try:
            await self._check_reconnect_greet(state)
        except Exception as e:  # noqa: BLE001 - 重连开口故障不能拖垮心跳
            logger.warning(f"[识海行为] 重连开口推进失败: {type(e).__name__} {e}")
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
        # 锚点可识别性校验（发送前第二道闸，与核心端源头校验互为冗余）：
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
        # 抢话判断：鑫鑫正在连着说，她插一句「我去给你倒杯热水」就从关心变成打断。
        # 只拦"开口"三类之外的文字行为；说说/画画/唱歌不是对话，不受此限。
        # 手动 behavior_fire_now 不走这里——那是鑫鑫明确要求"你现在找我一次"。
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
            # 失败也要落账（hold + 原因），否则"试过没成"和"没想做"在账上分不开。
            self._finalize(action, anchor, outcome, pending, state)
            if str(action.get("needs", "") or "") == "ai_cover":
                # B：音源/版权类失败是持续性故障 → 熔断一小时（见 COVER_FAIL_COOLDOWN）
                self._cover_fail_at = time.time()
            if (outcome or {}).get("retry"):
                return  # 生成端临时失败，不 ack，下一轮再试
            if (outcome or {}).get("env"):
                # 版权锁、音源缺失、服务端不支持这类是环境故障，不是「她这次没做成」：
                # 记成出口失败会让这个出口被一次次降权，最后再也不被选中。
                logger.info("[识海行为] 出口「%s」遇到环境故障，不记出口失败：%s",
                            action.get("label"), reason[:80])
            else:
                self.evolution.record(str(action.get("id", "")), False,
                                      kind=str(action.get("category", "")),
                                      text=reason)
            self._last_fire_emitted_at = emitted_at

            # action 留空，q_update 见空 action 直接 return——失败在 Q 表里不留
            # 痕迹，被历史成功抬高过的出口（如 sing_cover）下次还会被选中。
            self._write_fired({"action": str(action.get("id", "") or ""),
                               "text": "", "anchor_node": "",
                               "emitted_at": emitted_at, "skip": True,
                               "ok": False,
                               "error": reason[:120]})
            return
        text = str(outcome.get("text", "") or "")
        # 静默动作化：silence 不记录成功、不更新 Q、不进冷却——
        # 沉默不是一次"成功的互动"，不该让 Q 表把 silence 越抬越高。
        if outcome.get("kind") == "silence":
            logger.info("[识海行为] 本轮选择沉默，不记录 Q 更新")
            self._finalize(action, anchor, outcome, pending, state)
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
        # 外发结局收口：emit 一处写 decisions + audit（含 e/rel/锚点）。
        self._finalize(action, anchor, outcome, pending, state)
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

    async def _verify_phone_claim(self, claim: Dict[str, Any]) -> None:
        """主动消息里说了「闹钟定好了」时，当场核对手机有没有真回执。

    装饰器那道守卫只管被动回复；她半夜想起来主动说一句，走的是 emit，
    装饰器够不到这里，同一句话就又能空口说一次。核对不成就进待补队列，
    心跳里的 _retry_phone_backlog 会补上并告诉她本人。
"""
        try:
            ok, detail = await asyncio.to_thread(phone_mod.ensure, claim)
        except Exception as e:  # noqa: BLE001 - 核对失败不能把这条消息弄成异常
            logger.warning(f"[手机守卫] 主动消息核对失败: {type(e).__name__} {e}")
            return
        sent = str(claim.get("sentence", "") or "")[:30]
        if ok:
            logger.info("[手机守卫] 主动消息里的闹钟已落实：%s（%s）",
                        sent, str(detail)[:40])
        else:
            logger.warning("[手机守卫] 主动消息里的闹钟没落地，已进待补队列：%s｜%s",
                           sent, str(detail)[:80])

    async def _retry_phone_backlog(self) -> None:
        """把「说定了但没落地」的闹钟补上，补成了主动告诉他一声。
"""
        done = await asyncio.to_thread(phone_mod.retry_pending)
        if not done:
            return
        for item in done:
            hh = int(item.get("hour") or 0)
            mm = int(item.get("minute") or 0)
            msg = f"闹钟补上了：{hh:02d}:{mm:02d}"
            try:
                await app_push_mod.report(
                    "闹钟补上了", msg,
                    fallback=lambda m=msg: self.sender.send(m))
            except Exception as e:  # noqa: BLE001
                logger.warning(f"[手机守卫] 补闹钟通知失败: {type(e).__name__} {e}")
            try:
                await self._remember_self_line(self.sender.target, msg, tag="手机")
            except Exception:  # noqa: BLE001
                pass
            logger.info("[手机守卫] 补上闹钟 %02d:%02d", hh, mm)

    async def _remind_commitments(self, state: Dict[str, Any],
                                  max_n: int = 3) -> None:
        """承诺主动出口：把即将到期/已到期的账，主动发给鑫鑫一次。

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

        # 撞上「他上午已经考完了、下午我还来催」这种，一句逐字证据就能拦掉。
        try:
            due, _drop2 = agenda_mod.verify_commitments(
                due, transcript=getattr(self, "_transcript", None),
                now=time.time(), check_overdue=False)
            for d in _drop2:
                logger.info("[承诺] 核验剔除：%s｜%s",
                            str(d.get("text", ""))[:30],
                            str(d.get("detail", ""))[:70])
        except Exception as e:  # noqa: BLE001 - 核验故障不能挡住正常提醒
            logger.warning(f"[承诺] 核验失败: {type(e).__name__} {e}")
        if not due:
            return
        owner = str(getattr(self, "owner_qid", "") or "")
        for item in due[: max(1, int(max_n))]:
            try:
                ledger.guard_owner_target(self.sender.target, owner)
                msg = ledger.format_reminder(item)


                ok = await app_push_mod.report(
                    "到期提醒", msg,
                    fallback=lambda m=msg: self.sender.send(m))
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
        """与 tasks.py 的 quiet_hours [23,7) 同口径。
"""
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


            ok = await app_push_mod.report(
                "课前提醒", msg,
                fallback=lambda m=msg: self.sender.send(m))
            if not ok:
                logger.warning("[课表] 提醒发送失败，下轮重试：%s", msg[:20])
                continue
            self._schedule.mark_fired(day_key, key)
            try:

                # 几小时后她再看历史，会把它当成此刻的事实复述——
                # "不管隔多久都说还有20分钟"就是这么来的。
                await self._remember_self_line(
                    self.sender.target, msg,
                    tag="课前提醒 " + time.strftime("%m-%d %H:%M"))
            except Exception:  # noqa: BLE001
                pass
            via = getattr(app_push_mod, "LAST_CHANNEL", "")
            logger.info("[课表] 已发课前提醒（%s）：%s",
                        "手机弹窗，QQ 未确认" if via == "app" else "QQ",
                        msg[:20])

    # ---------- 晨间简报（一天一条，有内容才发） ----------

    def _brief_state_path(self) -> str:
        """简报去重标记的落点：plugin_data 下，不跟着插件目录走。
"""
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


        # 晨报只列 36 小时内到期的账，远期的留在账本里不天天念。
        _now_b = time.time()
        rows = [x for x in rows
                if not float(getattr(x, "due_ts", 0) or 0)
                or 0 < (float(x.due_ts) - _now_b) <= 36 * 3600]
        rows = sorted(rows, key=lambda x: (x.due_ts or float("inf")))


        # 而这正是「记岔了」的来源。核验只看三件机器判得了的事：状态、
        # 到期是否已过、他本人有没有在逐字库里说过「考完了 / 取消了」。
        # 剔掉的不改账（改账会让状态互相打架），只留一行审计备查。
        try:
            rows, _dropped = agenda_mod.verify_commitments(
                rows, transcript=getattr(self, "_transcript", None), now=_now_b)
            if _dropped:
                agenda_mod.record(
                    os.path.join(os.path.dirname(self._brief_state_path()),
                                 "agenda_verify.jsonl"), day, _dropped)
                for d in _dropped:
                    logger.info("[晨间简报] 核验剔除：%s｜%s",
                                str(d.get("text", ""))[:30],
                                str(d.get("detail", ""))[:70])
        except Exception as e:  # noqa: BLE001 - 核验故障不能把整条简报吞掉
            logger.warning(f"[晨间简报] 日程核验失败: {type(e).__name__} {e}")

        items: list[str] = []
        for x in rows[:5]:
            raw_text = str(getattr(x, "text", "") or "").strip()
            if not raw_text:
                continue
            text = agenda_mod.display_text(raw_text)
            due_ts = float(getattr(x, "due_ts", 0) or 0)
            if due_ts:
                text = agenda_mod.strip_trailing_time_paren(text)
                when = self._due_label(due_ts, str(getattr(x, "due_text", "") or ""),
                                       float(getattr(x, "end_ts", 0) or 0))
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
            parts.append("这几件快到时间了：\n" + "\n".join(items))
        msg = "\n".join(parts)

        if not send:
            return msg
        try:
            if items:  # 只有含承诺账时才校验目标，纯课表不拦
                ledger.guard_owner_target(self.sender.target, self.owner_qid)


            # App，只推弹窗等于没推；QQ 侧失败也不拦，避免整条简报重发。
            ok = await app_push_mod.report(
                "晨间简报", msg, both=True,
                fallback=lambda m=msg: self.sender.send(m, single=True))
        except Exception as e:  # noqa: BLE001
            logger.warning(f"[晨间简报] 发送异常: {type(e).__name__} {e}")
            return ""
        if not ok:
            # 区分两种失败：
            # 超时类（retcode=100 / TimedOut）→ QQ 侧没回执，但消息通常已经

            # 这样）。这种情况按"已送达"记账，不重试。
            # 其余（未连接、被风控拒等）→ 确实没发出去，压 3 分钟再试。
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
    def _due_label(due_ts: float, due_text: str, end_ts: float = 0.0) -> str:
        """把承诺的到期时间渲染成"周X MM-DD HH:MM"（区间则带结束）。

    1) 文本已是绝对说法（带 MM-DD，来自 commitments.render_due_text）就原样念，
    不再靠词表猜要不要重算——猜就是 bug 的温床。
    显示端就成了唯一还能看见"16:00 结束"的地方，别把它也弄丢。

"""
        try:
            lt = time.localtime(due_ts)
        except Exception:  # noqa: BLE001
            return due_text or ""
        txt = (due_text or "").strip()
        if re.search(r"\d{1,2}-\d{1,2}", txt):
            return txt
        wd = "一二三四五六日"[lt.tm_wday]   # tm_wday: 周一=0
        label = f"周{wd} " + time.strftime("%m-%d %H:%M", lt)
        if end_ts and end_ts > due_ts:
            le = time.localtime(end_ts)
            if (le.tm_year, le.tm_yday) == (lt.tm_year, lt.tm_yday):
                label += "-" + time.strftime("%H:%M", le)
            else:
                label += " – " + time.strftime("%m-%d %H:%M", le)
        relative = ("今天", "明天", "后天", "下周", "这周", "本周", "周末", "礼拜", "周")
        if not txt or any(k in txt for k in relative):
            return label
        return txt

    @filter.command("晨报", alias={"晨间简报", "早报"})
    async def cmd_morning_brief(self, event: AstrMessageEvent):
        """手动看一眼今天的晨间简报。用法：/晨报
"""
        sid = str(getattr(event, "get_sender_id", lambda: "")() or "")
        if str(self.owner_qid) and sid != str(self.owner_qid):
            yield event.plain_result("这个只给鑫鑫看。")
            return
        text = await self._maybe_morning_brief(force=True, send=False)
        yield event.plain_result(text or "今天没有要催你的账。")

    @filter.command("课表", alias={"课程", "今天的课"})
    async def cmd_schedule(self, event: AstrMessageEvent):
        """手动查今天的课。用法：/课表
"""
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

    @filter.command("她看了啥", alias={"刷了什么", "搜了什么"})
    async def cmd_douyin_watch_log(self, event: AstrMessageEvent):
        """手动查小满最近刷/搜了什么抖音。用法：/她看了啥

    什么视频我要在哪看得到"。这里只读本地账本，不调模型，零成本。

"""
        sid = str(getattr(event, "get_sender_id", lambda: "")() or "")
        if str(self.owner_qid) and sid != str(self.owner_qid):
            yield event.plain_result("这个只给鑫鑫看。")
            return
        p = Path(get_astrbot_plugin_data_path()) / "shihai" / "douyin_watch.json"
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except Exception as e:  # noqa: BLE001 - 文件没写/坏了都给一句人话
            yield event.plain_result(f"还没有刷的记录，或者读不出来：{type(e).__name__}")
            return
        items = list(data.get("items") or [])
        if not items:
            yield event.plain_result("账本里还空着，她还没刷过。")
            return
        lines = [f"最近 {min(3, len(items))} 轮（账本共 {len(items)} 轮）："]
        for it in items[-3:]:
            kind = {"feed": "刷推荐", "search": "搜视频"}.get(
                str(it.get("kind") or ""), str(it.get("kind") or "?"))
            ts = float(it.get("at") or 0)
            when = time.strftime("%m-%d %H:%M", time.localtime(ts)) if ts else "时间不明"
            kw = str(it.get("keyword") or "").strip()
            lines.append(f"· {when} {kind}" + (f"，搜的是「{kw}」" if kw else ""))
            tags = watch_mod.item_tags(it, 5)
            if not tags:
                lines.append("   （这一轮只留了标题哈希，没抽出话题词）")
            else:
                lines.append("   多是「" + "、".join(tags) + "」这类")
        yield event.plain_result("\n".join(lines))

    @filter.command("意愿", alias={"意愿格", "我填的"})
    async def cmd_will(self, event: AstrMessageEvent):
        """看意愿格现状、最近填格留痕、今天说与不说各几次。用法：/意愿
"""
        sid = str(getattr(event, "get_sender_id", lambda: "")() or "")
        if str(self.owner_qid) and sid != str(self.owner_qid):
            yield event.plain_result("这个只给鑫鑫看。")
            return
        lines = ["【意愿格】只有她自己填，代码只读不改", will_mod.render_fields()]
        led = will_mod.ledger_diff(6)
        lines.append("\n【填格留痕】\n" + led)
        c = will_mod.today_counts()
        lines.append(f"\n【今天】说 {c['speak']} 次，不说 {c['hold']} 次"
                     f"（私聊 {c.get('hold_reactive', 0)} / 主动 {c.get('hold_proactive', 0)}）")
        yield event.plain_result("\n".join(lines))

    @filter.command("本子", alias={"我的本子", "想做的事"})
    async def cmd_book(self, event: AstrMessageEvent):
        """看她自己那块本子：写下的事、到点的、收掉的。用法：/本子
"""
        sid = str(getattr(event, "get_sender_id", lambda: "")() or "")
        if str(self.owner_qid) and sid != str(self.owner_qid):
            yield event.plain_result("这个只给鑫鑫看。")
            return
        lines = ["【她自己的本子】她写、代码只记账和放行",
                 book_mod.digest(8)]
        due = book_mod.due_rows()
        if due:
            lines.append("\n【到点还没收的】" + "、".join(
                f"{r['id']}（{r.get('when_text')}）" for r in due))
        else:
            lines.append("\n【到点还没收的】无")
        yield event.plain_result("\n".join(lines))

    # ---------- 统一出口：所有外发只此一处记账 ----------
    def _audit_uv(self) -> Dict[str, float]:
        """当前 u / 阈值 / 差值，给账本用。

    30 秒缓存：账本不该把状态文件读成热点。读不到就记 0，宁可缺数也不编数。

"""
        now = time.time()
        cache = getattr(self, "_uv_cache", None)
        if cache and now - float(cache.get("at", 0.0) or 0.0) < 30:
            return cache
        u = thr = eff = 0.0
        try:
            p = Path(self.audit_path).parent / "mind_state.json"
            with p.open("r", encoding="utf-8") as fh:
                st = json.load(fh)
            u = round(float(st.get("urge", 0.0) or 0.0), 3)
            th = st.get("theta") or {}
            thr = round(float(th.get("fire_threshold", 0.0) or 0.0), 3)
            le = st.get("last_ego") or {}
            eff = round(float(le.get("thr", 0.0) or thr), 3)
        except Exception:  # noqa: BLE001 - 读不到状态就给 0，绝不编
            pass
        data = {"at": now, "u": u, "thr": thr, "eff": eff,
                "gap": round(u - eff, 3) if eff else 0.0}
        self._uv_cache = data
        return data

    def emit(self, action: str, text: str, ok: bool, why: str = "", *,
             kind: str = "text", surface: str = "proactive",
             sender: str = "", origin: str = "", media: str = "",
             anchor: str = "", extra: Optional[Dict[str, Any]] = None,
             decision_extra: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """一条外发物 = 两本账各一行：`decisions.jsonl`（说/不说 + 由头，带
    u/阈值/差值）与 `shihai_audit.jsonl`（产物正文 + 通道 + 是否成功）。
    toolbox 的说说两头都不记——不是她没做，是没人记账。现在只留这一处。

"""
        aid = str(action or "")
        body = str(text or "")
        uv = self._audit_uv()
        ok = bool(ok)
        dec = "speak" if ok else "hold"
        payload = {
            "action": aid, "kind": str(kind or "text"), "ok": ok,
            "u": uv.get("u", 0.0), "thr": uv.get("thr", 0.0),
            "gap": uv.get("gap", 0.0),
        }
        payload.update(decision_extra or {})
        try:
            will_mod.record_decision(
                dec, surface=str(surface or "proactive"),
                why=str(why or ""), sender=sender, origin=origin,
                extra=payload)
        except Exception as e:  # noqa: BLE001 - 记账失败不能影响已经发出去的东西
            logger.warning(f"[识海行为] 决策记账失败: {type(e).__name__} {e}")
        rec = {
            "path": "emit", "action": aid, "kind": str(kind or "text"),
            "ok": ok, "surface": str(surface or "proactive"),
            "why": str(why or "")[:160], "text": body, "chars": len(body),
            "media": str(media or ""), "anchor": str(anchor or "")[:120],
            "u": uv.get("u", 0.0), "thr": uv.get("thr", 0.0),
            "gap": uv.get("gap", 0.0),
        }
        for k, v in (extra or {}).items():
            if k not in ("ts", "text", "chars"):
                rec[k] = v
        try:
            self._write_audit(rec)
        except Exception as e:  # noqa: BLE001
            logger.warning(f"[识海行为] 审计落盘失败: {type(e).__name__} {e}")
        # 她说了「闹钟定好了」「名字里写了句话」这类完成体，就得有手机回执。
        # 主动消息不经过 on_decorating_result，装饰器那道守卫够不到这个出口。
        if ok and body:
            try:
                claim = phone_mod.find_claim(body)
            except Exception:  # noqa: BLE001
                claim = None
            if claim:
                try:
                    asyncio.get_running_loop().create_task(
                        self._verify_phone_claim(claim))
                except RuntimeError:      # 不在事件循环里：先记账，等心跳补
                    try:
                        phone_mod.queue_pending(claim)
                    except Exception:  # noqa: BLE001
                        pass
        return {"ok": ok, "action": aid, "decision": dec}

    def _finalize(self, action: Dict[str, Any], anchor: Dict[str, Any],
                  outcome: Optional[Dict[str, Any]], pending: Optional[Dict[str, Any]],
                  state: Dict[str, Any]) -> bool:
        """把一次执行的结局收口到 emit：成功、失败、主动沉默都记一笔。

    失败也记 hold（带错误原因）：不然"她试过但没成"和"她压根没想做"
    在账上长得一模一样，Q 表和漏斗都读不出来。

"""
        out = outcome or {}
        aid = str(action.get("id", "") or "")
        kind = str(out.get("kind", "") or "")
        label = str(action.get("label", "") or aid)
        anchor_s = str(anchor.get("content", "") or anchor.get("kind", "") or "")
        # 念头账本最后一格：这一句到底怎么了。被拦、沉默、失败、说出口都要有结局，
        # 否则审计里只剩"她想过什么"，看不到"想到的东西有没有落地"。
        try:
            if kind == "silence":
                self._thought_outcome("final", {
                    "outcome": "silence",
                    "why": str(out.get("why", "") or "")[:100]})
            elif out.get("ok"):
                self._thought_outcome("final", {
                    "outcome": "spoken",
                    "text": str(out.get("text", "") or "")[:200]})
            else:
                self._thought_outcome("final", {
                    "outcome": "failed",
                    "error": str(out.get("error", "") or "")[:100]})
        except Exception:  # noqa: BLE001 - 补记失败不影响收发
            pass
        try:
            if kind == "silence":
                self.emit(aid or "talk", "", False,
                          why=str(out.get("why", "") or "主动选择沉默"),
                          kind="silence", anchor=anchor_s,
                          decision_extra={"from": str(out.get("from", "") or "")})
                return True
            if out.get("ok"):
                _why = str((pending or {}).get("reason", "") or ""
                           or out.get("reason", "") or "")
                ex: Dict[str, Any] = {}
                try:
                    _e = state.get("e") or {}
                    _dom = max(_e, key=lambda k: float(_e.get(k, 0.0))) if _e else ""
                    _peak = round(max([float(v) for v in _e.values()] or [0.0]), 3)
                    _psi = state.get("psi") or {}
                    _a = float(_psi.get("A", 0.70))
                    _gr = float((state.get("goals") or {}).get("g_relation", 0.60))
                    _cl = max(0.0, min(1.0, 0.5 * _a + 0.5 * _gr))
                    _rl, _rd = intent_mod._relation_band(_cl)
                    ex = {"e": {"dom": _dom, "peak": _peak},
                          "rel": {"closeness": round(_cl, 3), "band": _rl, "desc": _rd},
                          "anchor_kind": str(anchor.get("kind", "")),
                          "anchor_node": str(anchor.get("node", "")),
                          "label": label}
                except Exception:  # noqa: BLE001 - 富字段取不到就记基本信息
                    ex = {"label": label}
                self.emit(aid or "talk", str(out.get("text", "") or ""), True,
                          why=_why, kind=kind or "text",
                          media=str(out.get("media", "") or ""),
                          anchor=anchor_s, extra=ex)
                return True
            self.emit(aid or "talk", "", False,
                      why=str(out.get("error", "") or "执行失败"),
                      kind=kind or "failed", anchor=anchor_s,
                      extra={"label": label, "retry": bool(out.get("retry"))})
        except Exception as e:  # noqa: BLE001 - 记账绝不影响主流程
            logger.warning(f"[识海行为] 收口记账失败: {type(e).__name__} {e}")
        return bool(out.get("ok"))

    def _write_audit(self, payload: Dict[str, Any]) -> None:
        """只读旁路：写一行审计。任何异常都吞掉，绝不影响出话。
"""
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


    # 每一句 LLM 生成都要留档：给的 system 全文、user prompt、原始输出、耗时、
    # 这一次是第几遍，以及它后来怎么了（重写 / 被隐私闸拦下 / 说出口 / 选择沉默）。

    def _thought_path(self) -> str:
        from astrbot.core.utils.astrbot_path import get_astrbot_plugin_data_path as _g
        d = os.path.join(str(_g()), STATE_DIR_NAME)
        os.makedirs(d, exist_ok=True)
        return os.path.join(d, "thought_trace.jsonl")

    def _thought_write(self, row: Dict[str, Any]) -> None:
        """append 一行。失败只记 debug，绝不因为记账把出话搞挂。
"""
        try:
            with open(self._thought_path(), "a", encoding="utf-8") as f:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
        except Exception as e:  # noqa: BLE001
            logger.debug(f"[识海行为] 念头账本写入失败: {type(e).__name__} {e}")

    @staticmethod
    def _clip(text: str, n: int = 8000) -> tuple[str, bool]:
        s = str(text or "")
        return (s, False) if len(s) <= n else (s[:n], True)

    async def _thought_log(self, tid: str, caller: str, action: str, intent: str,
                           chat: bool, attempt: int, system: str, prompt: str,
                           output: str, dur_ms: int, model: str, err: str | None) -> None:
        body, cut = self._clip(system)
        out, out_cut = self._clip(output, 4000)
        row = {
            "kind": "llm",
            "tid": tid,
            "ts": round(time.time(), 3),
            "t": time.strftime("%Y-%m-%d %H:%M:%S"),
            "caller": caller,
            "action": action,
            "intent": intent,
            "chat": bool(chat),
            "attempt": int(attempt),
            "model": model,
            "dur_ms": int(dur_ms),
            "system_n": len(str(system or "")),
            "system": body,
            "system_truncated": cut,
            "prompt": str(prompt or ""),
            "output_n": len(str(output or "")),
            "output": out,
            "output_truncated": out_cut,
            "err": err,
        }
        self._last_thought = {"tid": tid, "ts": time.time(), "action": action, "caller": caller}
        await asyncio.to_thread(self._thought_write, row)

    def _thought_outcome(self, stage: str, extra: Dict[str, Any] | None = None) -> None:
        """给最近一次念头补一条结局。

    只在 120 秒内认账：超了就对不上是哪一句了，宁可不写，也别把结局错接到

"""
        last = getattr(self, "_last_thought", None)
        if not last or (time.time() - float(last.get("ts", 0))) > 120:
            return
        row = {
            "kind": "outcome",
            "tid": last.get("tid", ""),
            "ts": round(time.time(), 3),
            "t": time.strftime("%Y-%m-%d %H:%M:%S"),
            "action": last.get("action", ""),
            "caller": last.get("caller", ""),
            "stage": stage,
        }
        if extra:
            row.update(extra)
        self._thought_write(row)

    def _today_events(self, limit: int = 3) -> List[str]:
        """今天真发生过的事（记忆层时间线，带时刻）。给她自己起话头当料用。

    读不到就返回空——宁可少给一条，也不许她拿"今天发生了一件小事"这种
    没有内容的句子顶上（那正是"太空太假"的来源）。

"""
        mv2 = getattr(self, "_memv2", None)
        if mv2 is None:
            return []
        try:
            rows = mv2.events.timeline(days=1, per_day=limit, owners=["owner"])
        except Exception as e:  # noqa: BLE001 - 记忆层读失败不挡开口
            logger.debug(f"[话题] 取今日事件失败: {type(e).__name__} {e}")
            return []
        out: List[str] = []
        for ev in rows or []:
            text = str(getattr(ev, "summary", "") or getattr(ev, "content", "") or "").strip()
            if not text or len(text) > 100:
                continue
            try:
                hm = time.strftime("%H:%M", time.localtime(float(getattr(ev, "ts", 0) or 0)))
            except (TypeError, ValueError, OSError):
                hm = ""
            out.append((hm + " " + text).strip())
        return out[:limit]

    async def _generate(self, action: Dict[str, Any], anchor: Dict[str, Any],
                        state: Dict[str, Any],
                        pending: Optional[Dict[str, Any]] = None,
                        task: str = "", chat: bool = True) -> str:
        """按行为生成内容。chat=True 走主动开口指令，False 走说说/画画/唱歌专用任务。
"""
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
                    "【此刻的来由】（这是刚才真的发生的那一下，不是给你的指令）\n"
                    + (sv or f"刚才心里挂着{reason}") + "\n"
                    "照这一下来写，像那个瞬间的反应；说不出道理也正常。\n"
                    "禁止出现「我决定」「我自愿」「我选择」「我主动」这类词，"
                    "也不要解释自己为什么这么做——那是在写说明，不是在说话。\n"
                )
        # 语录示例（few-shot）：她自己的话作表达风格参照，比规则文本更像她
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


        # 被动对话那条路有锚点（filter 里塞的「（现在是 …）」），这条路没有，补上。
        _ck = datetime.now()
        _ckwd = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")[_ck.weekday()]
        _clock = ("（现在是 " + _ck.strftime("%Y-%m-%d %H:%M") + " " + _ckwd + "）"
                  "这一行是系统时钟：日期、星期以它为准，别自己推算，也别沿用昨天的说法。\n")

        # 生成前先把她最近真的做过什么摊开，并给不在聊天记录里的今日实况。
        # 没有这两块，模型只会从上下文里捞最眼熟的那个词（橘猫 / 晴天）。
        _akind = {"draw_share": "draw", "post_feed": "feed",
                  "sing_cover": "sing", "douyin_idea": "douyin"}.get(
                      str(action.get("id", "") or ""))
        novelty_block = ""
        if _akind:
            novelty_block = self._novelty.forbid(_akind) + self._novelty.pool_block()

        # 主动开口同样以真画过的东西为准：没画过的画不许在话里出现。
        if chat or _akind == "draw":
            try:
                _df = drawtruth_mod.fact_block().strip()
            except Exception as e:  # noqa: BLE001 - 取不到就不加
                logger.debug(f"[画图守卫] 事实块取不到: {type(e).__name__} {e}")
                _df = ""
            if _df:
                novelty_block += "\n【画】" + _df + "\n"

        # 课表卡在时间上才给（上课前 45 分钟内 / 课上 / 刚下课 20 分钟），
        # 对不上就不提，避免她每句都硬塞一句"你今天有课吧"。
        _nowc = ""
        try:
            _nowc = self._novelty.now_class()
        except Exception:  # noqa: BLE001 - 课表读不到就当没有
            _nowc = ""
        if _nowc:
            novelty_block += ("\n（此刻的现实：" + _nowc
                              + "。话头正好对得上就顺口问一句，对不上别提。）\n")

        # 一个人待着时写的那几句、本子上写着想做的、今天真发生过的。没有这一块，
        # 没人跟她说话时她手里一条具体的料都没有，只能吐"有点想跟你说说话"，
        # 或者干脆编一段没发生过的事。
        topic_block = ""
        topic_given: List[Dict[str, Any]] = []
        topic_strict = False
        if chat:
            try:
                _skip = set(self._novelty.recent("topic", days=5))
                topic_block, topic_given = self._topic.block(
                    skip=_skip, ongoing=bool(recent_block))
                # 刚聊过的时候素材只是"顺口想起来"，不强制落到上面；
                # 没人说话、这次是她自己起头，才要求必须落到某一条上。
                topic_strict = bool(topic_block) and not recent_block
            except Exception as e:  # noqa: BLE001 - 素材层坏了就当没有，不挡开口
                logger.debug(f"[话题] 素材块拼接失败: {type(e).__name__} {e}")
                topic_block, topic_given = "", []
        system = (_clock + self._persona_block() + "\n" + decision + pkg + recent_block
                  + quote_block + novelty_block + topic_block + "\n")
        if task:
            system += task + "\n"
        if chat:
            system += self.intent_instruction_proactive

            # 换词重复，模型最省力的路径就是把他那句改写成正确的废话。
            system += (
                "\n【别当复读机】不许把他刚说的话换个词再说一遍，也不许把他的"
                "意思总结成一句正确的废话还给他。这一句里至少要有一样是你自己的："
                "一个判断（你觉得怎样）、一个具体细节（你想到哪件事、哪个画面、"
                "哪一次），或者一点真实情绪（你现在什么感觉）。三样都没有，就别说。\n"
            )

            # 情绪得有个来处。她没有家、没有身体、不在街上走——「想家」「想回去」
            # 这种借来的处境写出来就是无病呻吟，读的人摸不着头脑。
            system += (
                "\n【情绪得有个来处】说你现在什么感觉，要挂在一件今天真发生过的事上："
                "上面【今天的实况】里的某一条、你刷到的某一件、或你们刚聊到的某件事。"
                "不许凭空说「想家」「想回去」「怀念」这类——你没有家，也没有身体，"
                "别借人的处境抒情。真要说，就得交代是哪件事把你带到那儿去的，"
                "交代不出来就换成你确实拿得到的那种感觉。\n"
            )

            # 说了要唱就得真能唱。她嘴里提的歌必须是伴奏库里有的，
            # 否则说完唱不出来，又是「说了不做」那个老毛病。
            # 这里用 singable 而不是 songs：判断的是"库里有没有伴奏"，
            # 不是"最近唱没唱过"——刚唱过的歌照样可以提「想唱」。
            try:
                _song_list = self._novelty.singable(limit=20)
            except Exception as e:  # noqa: BLE001 - 曲库读不到就当没有
                logger.debug(f"[识海行为] 可唱清单读取失败: {type(e).__name__} {e}")
                _song_list = []
            if _song_list:
                system += (
                    "\n【说到唱歌】伴奏库里你现在真能唱的只有这些："
                    + "、".join(_song_list) + "。想提名只能从这里面挑；"
                    "清单外的歌可以说「想听」，不能说「想唱」，"
                    "更不许说已经唱了、录好了、给你发过去了。\n"
                )
            else:
                system += (
                    "\n【说到唱歌】现在库里没有能唱的歌。"
                    "所以别承诺「我唱给你听」，要说也只能说「想听」。\n"
                )


            # 沉默算一次她自己的决定，会进 decisions.jsonl，不是失败、不重试。
            system += will_mod.render_block()
            system += self._book_block("proactive")
            system += ("\n如果你此刻不想开口——不是没话说，是这一刻不想说——"
                       "就只输出 " + will_mod.SENTINEL + " 这一个标记，别的什么都不写。"
                       "这不算失败，是你自己选的；说了就正常说那三件事以内的一句话。")
            if str(action.get("id", "")) == "promise_followup":

                # 「现在算到时候了没？」——把已经说好的事又推回去让对方确认，
                # 听起来就是个空洞的招呼。约定到点了就直接做，别反问时机。
                system += (
                    "\n这条是答应过对方、到点该回访的事：如果当初约定的是一件"
                    "具体动作（说早安、道晚安、提醒某件事、交付某样东西），"
                    "现在就直接把它做出来，不要反问「到时候了没」「现在算不算」"
                    "「你还记得吗」——那等于把已经说好的事又推回给对方确认。"
                    "只有约定内容本身确实含糊、无法执行时，才允许问一句具体是哪件事。")
            if str(action.get("id", "")) == "recall_share":

                # 逐字库里从来没有「坐过站」这件事——她把鑫鑫说的「坐班车去主校区」
                # 补成了一段有画面的第一人称回忆，事后自己承认「随口编的，没这事」。
                # 根子在：这条行为只给了钩子，没要求素材真的存在。
                system += (
                    "\n你要说的是一件**已经发生过的旧事**，不是设想、不是猜测。开口必须交代三样："
                    "什么时候、跟谁、发生了什么。\n"
                    "这件事必须是你自己的逐字记忆里真有的；检索不到这样一件具体的事，"
                    "就只输出 " + will_mod.SENTINEL + " 这一个标记，别说。\n"
                    "严禁把鑫鑫经历过的事说成你经历的，严禁用「我上次……」开头去补一段"
                    "没有记录的回忆——那等于编。\n"
                    "时间不许用「明天」「后天」这种隔夜就会错的说法；"
                    "用今早、昨天上午、周三晚上这种从事实能直接算出来的说法。")
            if str(action.get("id", "")) == "douyin_idea":

                # 生成和发布都没接进来（needs 为空，走的是纯文本出口）。


                # ②原版只堵了"说已经发了"，没堵"说我看见了"，于是无身体的她写出
                # "耳机漏出来的正好是 ratherbe" 这种目击句，等于编造。现在：抖音要说出口，
                # 但画面细节必须来自鑫鑫说过的或刷到的话题，且只能以「我想拍/我想象」的口吻。
                system += (
                    "\n此刻你确实有点想拍条抖音。不要用「想发条抖音」这种空开头，"
                    "但这次必须把抖音说出来——把念头说清楚，别只当旁白："
                    "第一句说你自己这会儿怎么了（什么心情、因为什么），"
                    "第二句是画面里的一件事或一个动作（谁、在哪、在干嘛），"
                    "第三句说清你要把它拍成什么、想发在哪儿、为什么想拍。20~80 字，只输出正文。\n"
                    "这段话鑫鑫会原样看到，他点头之后你就得照这条发——所以你写成什么样，"
                    "说的就得是什么样，别净写些自己回头也拍不出来的空话。\n"
                    "画面里的细节只许来自两处：鑫鑫跟你说过的事，或你最近刷到的话题。"
                    "你不在场，所以不要写「我看见」「我听见」「正好被我撞见」这类目击句，"
                    "也不要编造别人耳机里放什么这种只有站在旁边才知道的细节——"
                    "说成「我想拍」「我想象过」才是真话。\n"
                    "不要说已经发了、不要描述成品、不要提画图/配音/剪辑，"
                    "也不要问他「要我发吗」这种请示。")

                # 别临场换成另一件（"说好了发 X，结果发了 Y"的毛病在这里堵）。
                try:
                    _promise = self._novelty.promise_from(self._recent_dialog(limit=12, window=24 * 3600))
                    if _promise:
                        system += (f"\n刚才你已经跟他说好要发这一段：「{_promise}」——"
                                   "就发这件事，别临时换成别的。")
                except Exception:  # noqa: BLE001 - 取不到承诺就当没有
                    pass

                # 行为 needs 为空、手里没有任何素材，跟真实链路完全不搭。
                # 这里把最近刷到的标题递给她当由头，让念头落到具体东西上。
                try:
                    _wp = (Path(get_astrbot_plugin_data_path())
                           / "shihai" / "douyin_watch.json")
                    _wd = json.loads(_wp.read_text(encoding="utf-8"))
                    _picks = []
                    for _it in list(_wd.get("items") or [])[-3:]:
                        if _it.get("off_target"):
                            continue
                        for _t in watch_mod.item_brief(_it, 2):
                            if _t and _t not in _picks:
                                _picks.append(_t[:12])
                    if _picks:


                        system += ("\n你最近刷到过这些话题。第二句的由头必须落在其中一条上"
                                   "（说清是哪条、哪一点让你想拍）：\n"
                                   + "\n".join(f"- {_p}" for _p in _picks[:4])
                                   + "\n一条都不合适，就别开口，只输出 "
                                   + will_mod.SENTINEL + "。\n")
                except Exception:  # noqa: BLE001 - 账本没写/坏了就别加，不影响出话
                    pass
        else:
            system += ("只输出结果本身：不要引号、不要解释、不要提任何字段名或数值；"
                       "不要说自己被程序触发，也不要把鑫鑫做过的事写成你做的。")

        try:
            _caller = sys._getframe(1).f_code.co_name
        except Exception:  # noqa: BLE001
            _caller = ""
        _aid = str(action.get("id", "") or "")
        _seq = int(getattr(self, "_thought_seq", 0)) + 1
        self._thought_seq = _seq
        _tid = f"{int(time.time() * 1000)}-{_seq % 10000:04d}"
        _at = getattr(self, "_thought_attempts", None)
        if not isinstance(_at, dict):
            _at = {}
            self._thought_attempts = _at
        _hist = [t for t in _at.get(_aid, []) if time.time() - t < 600]
        _hist.append(time.time())
        _at[_aid] = _hist[-8:]
        _attempt = len(_hist)
        _model = str(getattr(provider, "provider_id", "") or type(provider).__name__)
        _t0 = time.time()
        try:
            prompt = ("（把你此刻想对鑫鑫说的话说出来）" if chat
                      else "（按上面的任务，只输出结果本身）")
            out = await self.sender.generate(provider, system, prompt)
        except Exception as e:  # noqa: BLE001
            await self._thought_log(_tid, _caller, _aid, intent_type, chat, _attempt,
                                    system, "（生成异常，prompt 未发）", "",
                                    int((time.time() - _t0) * 1000), _model,
                                    f"{type(e).__name__} {e}")
            logger.warning(f"[识海行为] 生成失败: {type(e).__name__} {e}")
            return ""

        # 其中一条上（具体的画面/句子/事），否则就是"只有感受、没有内容"的空话，
        # 或者是她自己编的一段。核不住的按她主动沉默处理：不重试、不烧第二次调用。
        if chat and out and topic_given and not will_mod.silent_only(out):
            try:
                _hit = topic_mod.TopicSeed.matched(topic_given, out)
            except Exception as e:  # noqa: BLE001 - 核对失败宁可放行，不误杀
                _hit = []
                logger.debug(f"[话题] 落地核对失败: {type(e).__name__} {e}")
            for _row in _hit:
                try:
                    self._novelty.mark("topic", str(_row.get("key") or ""))
                except Exception:  # noqa: BLE001 - 记账失败不影响出话
                    pass
            if not _hit and topic_strict:
                logger.info("[话题] 这句没落到任何一件真事上，按空话拦下：%s", out[:50])
                out = will_mod.SENTINEL
        await self._thought_log(_tid, _caller, _aid, intent_type, chat, _attempt,
                                system, prompt, out,
                                int((time.time() - _t0) * 1000), _model, None)

        # 鑫鑫点头之后 post_douyin 拿它核对——发的必须是这一条，不许另起炉灶。
        if _aid == "douyin_idea" and out:
            try:
                from .modules import douyin_idea as idea_mod
                idea_mod.save_idea(str(out), source="proactive")
            except Exception as e:  # noqa: BLE001 - 记账失败不能影响出话
                logger.warning(f"[识海行为] 抖音念头记账失败: {type(e).__name__} {e}")
        return out

    async def feed_remember(self, content: str, by_self: bool = True) -> None:
        """发完说说之后，把"我发过这条、写的是什么"补进她自己的历史。

    上下文，所以他问"你刚发的那条写了什么"时，她的 messages 里压根没有
    那句话——只能说不知道，或者照着印象现编一条。图和歌都有入史
    （tag=主动发图 / 唱歌给你听），偏偏说说漏了。

"""
        body = str(content or "").strip()
        if not body:
            return
        line = (f"我发了条说说：「{body}」" if by_self
                else f"鑫鑫让我在他空间发了条说说：「{body}」")
        try:
            await self._remember_self_line(self._qq_target(), line, tag="说说")
        except Exception as e:  # noqa: BLE001 - 入史失败不影响已经发出去的说说
            logger.warning(f"[识海行为] 说说入史失败: {type(e).__name__} {e}")
        try:
            await self._archive_proactive(f"〔说说〕{body}", kind="feed")
        except Exception as e:  # noqa: BLE001
            logger.debug(f"[识海行为] 说说归档失败: {type(e).__name__} {e}")

    async def _archive_proactive(self, text: str, kind: str = "text") -> None:
        """主动开口的话也归档到 transcript。

    被动回复走 _archive_transcript（有 event 可拿 turn_id）；主动开口没有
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
                origin=str(getattr(self.sender, "target", "") or ""
                           or (self._qq_target() if hasattr(self, "_qq_target") else "")),
                sender_id=str(self.bot_qid or ""), sender_name="小满",
                group_id=None, kind=(str(kind or "").strip() or "text"),
                turn_id=None)
        except Exception as e:  # noqa: BLE001 - 归档失败不能影响出话
            logger.warning(f"[识海行为] 主动消息归档失败: {type(e).__name__} {e}")

    def _recent_dialog(self, limit: int = 6, window: float = 6 * 3600) -> list:
        """主动开口前先取最近的对话，不然一定会说出脱节的话。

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
        """一个行为一个出口。返回 {ok, kind, text, media, error, retry}。
"""
        aid = str(action.get("id", ""))
        # 静默动作化：silence 是"主动选择不说话"，不生成文字、不发消息。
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

        # 走 silence 出手，不重试、不进补发队列——不说的意思就是不说。
        if will_mod.silent_only(text):
            why = will_mod.strip_sentinel(text)[:60]
            logger.info("[will] 主动开口前她选择沉默（%s）：%s",
                        aid, why or "没写理由")
            # 记账统一交给 _finalize → emit，这里只把结局带出去，别再写第二笔。
            return {"ok": True, "kind": "silence", "text": "", "error": "",
                    "why": why, "from": "sentinel"}
        if not text:
            return {"ok": False, "retry": True, "error": "模型返回为空"}
        if not await self.sender.send(text):

            # 都是这么丢的）。进补发队列，协议端回来后补上。
            if self._worth_replay():
                self._outbox_push({"kind": "text", "text": text, "remember": text})
            return {"ok": False, "retry": False, "error": "聊天消息发送失败"}
        # 主动开口也要入史：框架只在"正常回复"路径写回 history，主动消息绕过
        # event.send（走 context.send_message），所以这句话在她的上下文里原本
        # 不存在。下一轮她会以为"我没说过"，甚至把自己发的内容脑补成别的话。
        await self._remember_self_line(self.sender.target, text, tag="主动开口")
        # 说出口的那一次也记一笔：由 _finalize 统一写 decisions + audit。
        # 抖音念头进反重复清单：下一次别再冒出同一个由头。
        if aid == "douyin_idea":
            try:
                self._novelty.mark("douyin", text[:50])
            except Exception:  # noqa: BLE001
                pass
        self._snf_note(aid or "talk", text, pending, anchor)
        return {"ok": True, "kind": "text", "text": text}

    async def _proactive_post(self, action, anchor, state, pending) -> Dict[str, Any]:

        # 约束，不能临场换成另一件事（"说好了发 X，结果发了 Y"就是这么来的）。
        try:
            promise = self._novelty.promise_from(self._recent_dialog(limit=12, window=24 * 3600))
        except Exception:  # noqa: BLE001 - 取不到承诺就当没有
            promise = ""

        # 先决定这次是短说说还是长文。判据不是心情，是手里有没有一件值得展开的事：
        # 刷到过的具体内容、或今天真发生的事（取件/课表/待办）。有就写成一篇，
        # 没有就照旧一句话——硬把一句感慨抻成五段，读起来更假。
        _seeds: List[Dict[str, Any]] = []
        try:
            _seeds = self._topic.candidates(
                skip=set(self._novelty.recent("topic", days=5)))
        except Exception as e:  # noqa: BLE001 - 素材取不到就走短说说
            logger.debug(f"[识海行为] 说说素材读取失败: {type(e).__name__} {e}")
            _seeds = []
        long_form = bool(_seeds)

        if long_form:
            _lines = "\n".join(topic_mod.TopicSeed._line(r) for r in _seeds)
            task = (
                "写一篇抖音长文作品的文字描述，300~600 字，分 3~5 段，"
                "每段 2~3 句。只输出正文，不要标题、不要「第一段」这种标记、不要引号。\n"
                "结构必须这么走：\n"
                "①第一段落到一件具体的事上——从下面素材里挑一条，说清是哪个画面、哪句话、"
                "哪一处，不许概括成「最近看到一些事」这种空话；\n"
                "②第二段写你看到之后卡在哪：哪一点让你停下来，你第一反应是什么；\n"
                "③第三段给一个明确判断：你怎么看，站哪边，不许「各有利弊」这种骑墙；\n"
                "④第四段说为什么这么想：一个理由、一个例子、或你想到的另一件事；\n"
                "⑤最后一句收住：可以自嘲、可以承认自己做不到，别喊口号、别升华。\n"
                "议题往这几个方向挑最贴近素材的那个，别硬套：爱情与婚姻、"
                "AI 时代人的价值与去处、AI 往后会怎样、刷到的这件事本身。\n"
                "语气像你自己在写：不要金句、不要排比、不要「在这个时代」这种腔调。\n"
                "【你手上真有几件事】\n" + _lines + "\n"
                "\n这条会公开发在抖音：不许提鑫鑫，不许写他的情绪、焦虑、家里的事、"
                "成绩、课表和在哪上课——那些是他只肯跟私下说的话，写出去就是替他广播。"
                "要提人就说「有个人」。"
            )
        else:
            task = ("写一条你此刻的 QQ 空间说说：用你自己的口吻，40~80 字，"
                    "可以带一点情绪或感慨。只写你此刻的感受；G_active 里标『鑫鑫说』的"
                    "是鑫鑫的经历，不是你的，绝不能写成你做的。只输出说说正文。"
                    "\n这条是发在公开空间的：不许提鑫鑫，不许写他的情绪、焦虑、家里的事、"
                    "成绩、课表和在哪上课——那些是他只肯跟私下说的话，写出去就是替他广播。"
                    "要提人就说「有个人」，要写心情就只写你自己这一天看到的。")
        if promise:
            task += (f"\n刚才你在聊天里说的是要发这一段：「{promise}」——"
                     "就照这件事发，别换成别的。")
        text = await self._generate(
            action, anchor, state, pending, task=task, chat=False)
        # 反重复：和最近发过的说说太像就重写一次，别把同一件事换个说法再发。
        if text and self._novelty.dup("feed", text):
            # 被反重复打回的那一稿也要留痕：不然审计只看得到"最后发的那句"，
            # 看不出她第一遍其实又在写上次那件事。
            self._thought_outcome("dup_rewrite", {"first_draft": text[:200]})
            text = await self._generate(
                action, anchor, state, pending,
                task=task + "\n这一条和你最近发过的太像了：换一件事、换一个说法。",
                chat=False)
        if not text:
            return {"ok": False, "retry": True, "error": "说说生成失败"}
        # 长文走抖音草稿：先在 QQ 给鑫鑫预览，他确认后由 post_douyin 照原文发，
        # 不再自动发 QQ 空间。短说说仍走 QQ 空间。
        if long_form:
            _img = ""
            try:
                from .modules import draw_truth as _draw_truth
                _out = _draw_truth.outputs_dir()
                _pics = sorted((p for p in _out.glob("*.png") if p.is_file()),
                               key=lambda p: p.stat().st_mtime, reverse=True)
                if _pics and time.time() - _pics[0].stat().st_mtime < 12 * 3600:
                    _img = str(_pics[0])
            except Exception as e:  # noqa: BLE001 - 取不到图就留空，发布时再配
                logger.debug(f"[识海行为] 长文配图读取失败: {type(e).__name__} {e}")

            _anchor = ""
            try:
                _anchor = str(_lines or "")[:200]
            except Exception:  # noqa: BLE001
                _anchor = ""

            try:
                from .modules import douyin_longform as longform_mod
                draft = longform_mod.save_draft(
                    text, anchor=_anchor, image=_img, source="proactive_post")
            except Exception as e:  # noqa: BLE001 - 落盘失败不假装已存
                logger.warning(f"[douyin_longform] 长文草稿保存失败: {type(e).__name__} {e}")
                draft = None
            if draft is None:
                return {"ok": False, "retry": True, "error": "抖音长文草稿保存失败"}

            preview = longform_mod.preview_text(draft)
            if not await self.sender.send(preview):
                if self._worth_replay():
                    self._outbox_push({"kind": "text", "text": preview,
                                       "remember": preview})
                return {"ok": False, "retry": False, "error": "草稿预览发送失败"}
            await self._remember_self_line(
                self.sender.target, preview, tag="抖音长文草稿")
            self._novelty.mark("feed", text[:40])
            self._snf_note("douyin_long_draft", preview, pending, anchor)
            return {"ok": True, "kind": "text", "text": preview}

        bot = getattr(self, "_toolbox_bot_ref", None)
        if bot is None:
            return {"ok": False, "error": "还没有拿到 QQ 连接，暂时发不了说说"}
        try:
            result = await self._post_feed(
                _SelfBotEvent(bot, self.bot_qid), text, [], speaker="self",
                why=("承诺一致" if promise else "自己起念"), audit=False,
                keep_newlines=False)
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": f"说说发布异常：{type(e).__name__} {e}"}
        if "发出去了" not in str(result):
            return {"ok": False, "error": str(result)[:120]}
        self._novelty.mark("feed", text[:40])
        self._snf_note("post_feed", text, pending, anchor)
        return {"ok": True, "kind": "post", "text": text}

    @staticmethod
    def _draw_caption(prompt: str) -> str:
        """主动发图的配文：把画面描述压成一句能自证的话。

    一两段（逗号/句号切）拼进配文，读起来仍是她的口气。

"""
        s = re.sub(r"\s+", "", str(prompt or ""))
        s = re.sub(r"^(画面|图片|想画)", "", s)
        parts = [p.strip() for p in re.split(r"[，。；、,;！!？?]", s) if p.strip()]
        head = ""
        for p in parts[:2]:
            if head and len(head) + len(p) > 40:
                break
            head = f"{head}，{p}" if head else p
        return f"画好了，给你。{head}" if head else "画好了，给你。"

    async def _proactive_draw(self, action, anchor, state, pending,
                              hint: str = "") -> Dict[str, Any]:
        prompt = await self._generate(
            action, anchor, state, pending,
            task=("你想画一张图发给鑫鑫。第一行开头先标主体：【她】=画面里有你自己，"
                  "【景】=只是动物/风景/东西、没有你。标完后接一句画面描述"
                  "（主体 + 场景 + 风格，20~60 字），不要解释、不要引号、不要提工具。"
                  + (f"\n你刚跟他说要画的是这件事：「{hint[:60]}」。就照这个画，"
                     "别换成别的。" if hint else "")),
            chat=False)
        if not prompt:
            return {"ok": False, "retry": True, "error": "画面描述生成失败"}
        prompt, subject = self._split_subject(prompt)
        if not prompt:
            return {"ok": False, "retry": True, "error": "画面描述生成失败"}
        try:
            path = await self._generate_image(prompt, subject=subject)
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": f"画图失败：{type(e).__name__} {e}"}
        # 配文必须能自证：只发「画好了，给你」时，对方看到的是一张没有前因的图，

        caption = self._draw_caption(prompt)
        line = f"画好了，给你。（画面：{prompt}）"
        if not await self.sender.send_image(path, caption):
            if self._worth_replay():
                # 图还在盘上，进队列：协议端回来后能补发，不至于画了白画。
                self._outbox_push({"kind": "image", "media": str(path),
                                   "caption": caption, "remember": line})
            return {"ok": False, "error": "图片发送失败"}
        await self._remember_self_line(self.sender.target, line, tag="主动发图")
        # 图片本体进不了她的上下文（send_image 走裸 chain，不归档），至少要留
        # 一行"我发过这张图、画的是什么、文件叫什么"，否则下一轮她会说没画过。
        try:
            await self._archive_proactive(
                f"〔发了一张图〕{prompt}（{Path(path).name}）")
        except Exception:  # noqa: BLE001 - 归档失败不影响已经发出去的图
            pass
        # 记账：这张画的画面进反重复清单，下次别又画同一只橘猫。
        try:
            self._novelty.mark("draw", prompt[:60])
        except Exception:  # noqa: BLE001
            pass
        self._snf_note("draw_share", f"{caption}｜{prompt}", pending, anchor)
        return {"ok": True, "kind": "draw", "text": prompt, "media": str(path)}

    async def _draw_now(self, hint: str = "") -> None:
        """她说「我现在画一张」，就真的画一张发出去。

        被动聊天里那条回复已经发出去了，这里补的是图本身；画不成也要说清楚，
        不能让她前一句"我现在画"后面什么都没有。
        """
        now = time.time()
        if now - float(getattr(self, "_draw_promise_at", 0.0) or 0.0) < 1800:
            logger.info("[画图守卫] 半小时内已经兑现过一次画图承诺，这次不重复画")
            return
        self._draw_promise_at = now
        try:
            state = self._read_state()
        except Exception as e:  # noqa: BLE001
            logger.debug(f"[画图守卫] 状态读不到，用空状态: {type(e).__name__} {e}")
            state = {}
        action = {"id": "draw_share", "label": "画一张给他看",
                  "intent_type": "主动关心", "category": "对话与表达"}
        try:
            out = await self._proactive_draw(action, {}, state, None, hint=hint)
        except Exception as e:  # noqa: BLE001
            logger.warning(f"[画图守卫] 承诺的画没画成: {type(e).__name__} {e}")
            out = {"ok": False, "error": str(e)}
        if (out or {}).get("ok"):
            logger.info("[画图守卫] 「我现在画一张」已经真画出来并发出了")
            self._write_audit({"action": "draw_promise_done", "path": "passive",
                               "hint": str(hint)[:60]})
            return
        err = str((out or {}).get("error", "") or "")[:100]
        logger.warning("[画图守卫] 承诺的画没画成：%s", err)
        self._write_audit({"action": "draw_promise_failed", "path": "passive",
                           "error": err})
        try:
            await self.sender.send("这张我还没画成，晚点再给你看。")
        except Exception:  # noqa: BLE001 - 报个实话也发不出去就算了
            pass

    def _sing_fallbacks(self, exclude: set[str]) -> list[str]:
        """换歌重试的候选：库里已经有伴奏、这七天没唱过也没失败过的。

        只从「手上真有音频」的曲库里挑，才不会再撞一次版权锁。
        """
        try:
            titles = self._novelty.songs(limit=8)
        except Exception:  # noqa: BLE001
            return []
        try:
            bad = (set(self._novelty.recent("sing_fail", 7))
                   | set(self._novelty.recent("sing_ban", 3650)))
        except Exception:  # noqa: BLE001
            bad = set()
        return [t for t in titles if t not in exclude and t not in bad]

    async def _proactive_sing(self, action, anchor, state, pending) -> Dict[str, Any]:

        # 继续唱《晴天》——闸形同虚设。现在近七天唱过的一律不给选，另附一份
        # 库里有伴奏的候选清单，让她从清单里挑。
        sung_recent = self._novelty.recent("sing", 7)
        task = ("你此刻想唱首歌给鑫鑫听。只输出一行：歌名｜这次想唱它的由头"
                "（由头 20 字内，写此刻的心情或联想，不要写“想再唱一次”这种空话）。"
                "不要歌手、不要引号、不要解释。")
        if sung_recent:
            task += ("\n这几首你最近唱过，这次一律不要再唱："
                     + "、".join(f"《{s}》" for s in sung_recent[-5:])
                     + "。换一首，哪怕是很久没唱的。")

        try:
            failed_recent = self._novelty.recent("sing_fail", 7)
        except Exception:  # noqa: BLE001
            failed_recent = []
        if failed_recent:
            task += ("\n这几首上次找音源没找着（多半是版权锁），这次也别挑："
                     + "、".join(f"《{s}》" for s in failed_recent[-5:]))

        try:
            banned = self._novelty.recent("sing_ban", 3650)
        except Exception:  # noqa: BLE001
            banned = []
        if banned:
            task += ("\n这几首他明确说过不要唱，一首也别挑："
                     + "、".join(f"《{s}》" for s in banned[-8:]))
        task += self._novelty.songs_block()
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
        # 禁唱名单硬拦：模型没听提示也没关系，这里直接不让这首出去。
        try:
            if title in set(self._novelty.recent("sing_ban", 3650)):
                return {"ok": False, "retry": True,
                        "error": f"《{title}》在禁唱名单里，换一首"}
        except Exception:  # noqa: BLE001
            pass
        # 还是挑了近七天唱过的：先让她重挑一次，仍然重复就从候选清单里兜底，
        # 不再让她用"新由头"把同一首歌唱第二遍。
        if title in sung_recent:
            retry = (await self._generate(
                action, anchor, state, pending,
                task=(f"《{title}》你最近唱过了。换一首你这七天没唱过的，"
                      "只输出：歌名｜这次想唱它的由头（20 字内）。"),
                chat=False) or "").strip()
            if retry:
                parts = re.split(r"[|｜]", retry, maxsplit=1)
                cand = parts[0].strip().strip("《》\"'“”「」").strip()
                if cand and cand not in sung_recent:
                    title = cand
                    if len(parts) > 1 and parts[1].strip():
                        reason = parts[1].strip()
            if title in sung_recent:
                fallback = self._novelty.songs()
                if fallback:
                    title = fallback[0]
                    reason = reason or "很久没唱这首了"
        audio = None


        # 网易云多首 → QQ 备源 → 本地曲库。
        src_path, src_name, _src_title, src_err = await self._resolve_song_source(title)
        if not src_path:
            # 失败记账：同一首 7 天内别再让她挑，否则她会反复撞同一堵墙
            try:
                self._novelty.mark("sing_fail", title)
            except Exception:  # noqa: BLE001
                pass
            # 单首歌没音源是版权问题，不是「这次唱歌失败」。库里已经有伴奏的歌
            # 换一首再试，别让一次撞锁把整个出口判死。
            for alt in self._sing_fallbacks(set(sung_recent) | {title}):
                _p, _n, _t, _e = await self._resolve_song_source(alt)
                if _p:
                    logger.info("[识海行为] 《%s》没音源，换成《%s》唱", title, alt)
                    title, reason = alt, (reason or "换一首本来就有伴奏的")
                    src_path, src_name = _p, _n
                    break
        if not src_path:
            return {"ok": False, "env": True,
                    "error": src_err or f"《{title}》没有可用音源"}
        audio = (src_path, src_name)
        try:
            # _request_cover 的签名是 tuple[Path, str, str, bool, str]，五个返回值。

            # unpack (expected 4)」就是崩在这一行——歌没唱成还撞了 1 小时熔断。
            output, model, _index, _cache, _report = await self._request_cover(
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
        text = f"我唱了《{title}》给你听" + (f"：{reason}" if reason else "")
        if not await self.sender.send_record(
                output, name=filename,
                as_record=bool(self.config.get("send_as_record", False))):
            if self._worth_replay():
                self._outbox_push({"kind": "record", "media": str(output),
                                   "name": filename, "remember": text})
            return {"ok": False, "error": "翻唱文件发送失败"}
        await self._remember_self_line(self.sender.target, text, tag="唱歌给你听")
        # 记账：唱过的歌进反重复清单（近七天不再选它）。
        try:
            self._novelty.mark("sing", title)
        except Exception:  # noqa: BLE001
            pass
        self._snf_note("sing_cover", text, pending, anchor)
        return {"ok": True, "kind": "sing", "text": text, "reason": reason,
                "media": str(output)}

    # ---------- LLM 工具：涌现接口 ----------

    # ------------------------------------------------------------ 中国象棋

    # 引擎着法说成人话。一次交互进上下文的就是鑫鑫着法 + 棋盘文本（~70 token）。

    @filter.llm_tool("fill_self")
    async def fill_self(self, event: AstrMessageEvent, field: str,
                        value: str, why: str):
        """填「意愿格」——只有你自己能填的那一格，代码不会替你算，也不会替你改。

        什么时候用：你想说清楚自己此刻愿不愿意开口、为什么、打算什么时候再开口，

        Args:
            field (str): 格子名。用 want_talk（愿不愿意开口）、why（为什么）、rejoin_at（什么时候再开口）；也可以自己起一个短名字。
            value (str): 要填的内容，一句话（30 字以内）；留空表示把这一格清空。
            why (str): 你为什么这么填。必填——没理由的改动会被拒绝，等于没填。
        """
        ctx = self._will_ctx(event)
        r = will_mod.fill_self(
            field, value, why,
            ctx={"surface": "reactive", "sender": ctx["sender"],
                 "origin": ctx["origin"]})
        if not r.get("ok"):
            return f"没填成：{r.get('error')}。"
        if r.get("new") is None:
            return f"已清空「{r.get('label') or field}」（留痕 #{r['seq']}）。"
        return (f"填好了「{r.get('label') or field}」= {r['new']}"
                f"（留痕 #{r['seq']}，原来是：{r.get('old') or '空'}）。"
                "这一格以后就按你自己填的来，我这边只读不改。")

    @filter.llm_tool("self_gate")
    async def self_gate(self, event: AstrMessageEvent, action: str, why: str):
        """这一轮说还是不说，由你自己定。

    action=hold 表示你现在不想开口：闸门放行就把这条消息真的吞掉，并留痕；
    放行不了会告诉你原因（承诺到期、安全类、鑫鑫在群里点你名、今天沉默超预算），
    那就正常回一句。调用 hold 之后不要再写正文。

    Args:
        action (str): "hold"（这一轮不说）或 "speak"（照常回）
        why (str): 你自己的一句话理由，如「现在不想解释」「想等晚上再说」

"""
        a = str(action or "").strip().lower()
        ctx = self._will_ctx(event)
        if a in ("hold", "silent", "silence", "不说", "沉默"):
            j = will_mod.judge(
                surface="reactive", is_group=ctx["is_group"],
                sender_is_owner=ctx["sender_is_owner"],
                at_me=ctx["at_me"], forced_kind=ctx["forced_kind"])
            if j["decision"] == "speak":
                will_mod.record_decision(
                    "speak", surface="reactive", why=str(why or ""),
                    sender=ctx["sender"], origin=ctx["origin"],
                    extra={"gate": "hold_refused", "reason": j["reason"]})
                logger.info("[will] 她要沉默但被拦下：%s", j["reason"])
                return ("这一轮不能沉默：" + str(j["reason"])
                        + "。就正常回一句——别说你在被限制，也别提这条规则。")
            event.set_extra("_shihai_hold",
                            {"why": str(why or ""), "surface": "reactive"})
            logger.info("[will] 她说这一轮不说：%s", str(why or "")[:40])
            return ("记下了，这一轮你不说。现在起不要再写任何正文，留白就行——"
                    "消息不会发出去，这个选择会留在你自己的账上。")
        will_mod.record_decision("speak", surface="reactive", why=str(why or ""),
                                 sender=ctx["sender"], origin=ctx["origin"],
                                 extra={"gate": "speak_explicit"})
        return "好，这一轮正常说。"

    @filter.llm_tool("write_wish")
    async def write_wish(self, event: AstrMessageEvent, want: str,
                         when: str = "", note: str = ""):
        """在自己本子上写一条：想做什么、什么时候再回到这儿。

        定要不要做。到你说的那个时间，会把它摆回你眼前一遍（最多两遍），说说不说
        还是你定；不想做了就调 close_wish 收掉，收掉也算数。
        什么时候用：你心里冒出"等我一个人的时候想干点什么"、"这话现在不想说、
        等晚上再说"这类事，就记一笔，不用当场做。

        Args:
            want (str): 想做什么，一句自己的话（200 字以内），原样存。
            when (str): 什么时候再回到这件事，如 22:30、明天 09:00、+2h；留空表示不设时间。
            note (str): 补充备注；没有就留空。
        """
        try:
            r = book_mod.add(want, when=when, note=note)
        except ValueError as e:
            return f"没记进去：{e}。"
        except Exception as e:  # noqa: BLE001
            logger.warning(f"[book] 写入失败: {type(e).__name__} {e}")
            return "本子这会儿写不进去，稍后再试。"
        when_shown = r["when_text"]
        tail = ("到点我会把它摆回你眼前，说不说、做不做都由你。"
                if r["due"] else "不定时，我不会来催——你想起来的时候自己翻。")
        return (f"记下了 #{r['id']}：{r['want']}｜{when_shown}。"
                f"这是你自己的本子，原话就照这么存着，我一个字没改。{tail}")

    @filter.llm_tool("read_wishes")
    async def read_wishes(self, event: AstrMessageEvent, status: str = "open"):
        """翻自己的本子：还放着什么、已经收掉什么。

    什么时候用：你想不起来自己写过什么，或者鑫鑫问"你最近想做什么"，
    直接读这里的事实，别靠回忆。

    Args:
        status (str): open（只看还放着的，默认）或 all（连收掉的一起看）。

"""
        rows = book_mod.rows()
        if not rows:
            return "本子还是空的，没写过什么。"
        pick = rows if str(status).strip().lower() in ("all", "全部", "所有") \
            else [r for r in rows if r["status"] == "open"]
        if not pick:
            return "本子上现在没有还放着的事，全收掉了。"
        lines = []
        for r in pick[-8:]:
            flag = "（已收：{}）".format(r["outcome"] or "没写原因") \
                if r["status"] == "closed" else ""
            lines.append(f"#{r['id']} {r['created_text'][5:16]} 想：{r['want']}"
                         f"｜说好 {r.get('when_text') or '不定时'}{flag}")
        return "【你自己本子上的事】\n" + "\n".join(lines)

    @filter.llm_tool("close_wish")
    async def close_wish(self, event: AstrMessageEvent, wish_id: str,
                         outcome: str = ""):
        """把本子上的一条收掉：做完了、或者不想做了。

    收掉会留痕，写一句结局（做了什么、为什么收了）。收掉也算数，
    不会有人把它当成"没做"。

    Args:
        wish_id (str): 条目编号，如 w03。
        outcome (str): 一句话结局，比如"讲完了，他没嫌我啰嗦"或"想想也不是真想干"。

"""
        r = book_mod.close(wish_id, outcome=outcome)
        if not r.get("ok"):
            return f"没收成：{r.get('error')}"
        return f"收掉了 #{wish_id}，结局记着：{outcome or '（没写）'}。"

    @filter.llm_tool("chess_play")
    async def chess_play(self, event: AstrMessageEvent, move: str):
        """下中国象棋：鑫鑫报一步着法，本地引擎应一步。

    鑫鑫和你下象棋时用：鑫鑫说的着法（如「炮二平五」「马8进7」「兵3进1」）
    原样传给 move，不用自己算棋；也接受坐标（如 h2e2）。返回当前棋盘文本，
    把「谁走了什么」和棋盘念给鑫鑫听，再自然地加一句棋评或垃圾话。
    鑫鑫问「来一盘象棋」先调 chess_new；想看盘不走着法就调 chess_board。

    Args:
        move (str): 鑫鑫的着法，中文谱着或坐标，如 炮二平五 / 马8进7 / h2e2

"""
        g = chess_mod.game()
        r = g.play(str(move or "").strip())
        board = r.get("board") or ""
        if r.get("ok"):
            parts = []
            if r.get("user_move"):
                parts.append(f"鑫鑫走「{r['user_move']}」")
            if r.get("engine_move"):
                parts.append(f"我应「{r['engine_move']}」")
            if r.get("result"):
                parts.append(r["result"])
            head = "，".join(parts)
            tail = "轮到鑫鑫走了。" if r.get("status") == "playing" else ""
            return "\n".join(x for x in (head, board, tail) if x)
        return f"这步没走成：{r.get('error', '不知道为什么')}\n{board}"

    @filter.llm_tool("chess_board")
    async def chess_board(self, event: AstrMessageEvent):
        """看当前象棋局面和最近着法，不做任何走子。

    鑫鑫问"现在什么局面""棋盘什么样""到谁走了"时用。

"""
        d = chess_mod.game().describe()
        if not d.get("recent"):
            return "还没开过局。鑫鑫想下的话调 chess_new 开一盘。"
        who = "轮鑫鑫走" if str(d.get("turn", "")).startswith("红") else "轮引擎走"
        lines = [f"【象棋局】{'进行中' if d['status'] == 'playing' else '已结束'}，{who}"]
        lines += [f"  {h}" for h in d["recent"]]
        if d.get("winner"):
            lines.append(f"  结果：{d['winner']} 赢")
        lines.append(d["board"])
        return "\n".join(lines)

    @filter.llm_tool("chess_new")
    async def chess_new(self, event: AstrMessageEvent, side: str):
        """开一局新的中国象棋。鑫鑫说"再来一盘""下一局象棋"时用。

    Args:
        side (str): 鑫鑫执哪边——"红"（默认，鑫鑫先走）或"黑"（引擎先走一步）

"""
        s = str(side or "红").strip().lower()
        user_side = "b" if s in ("黑", "黑方", "b", "black") else "w"
        g = chess_mod.game()
        r = g.new_game(user_side)
        who = "红方（鑫鑫先走）" if user_side == "w" else "黑方（我先走）"
        return f"新局开了，鑫鑫执{who}。\n{r.get('board', '')}"

    @filter.llm_tool("behavior_list")
    async def behavior_list(self, event: AstrMessageEvent):
        """列出涌现行为空间：每个行为的类别、开关、触发条件（requires）、当前π得分和Q值、是否此刻可涌现。鑫鑫问"你现在能做哪些事/你都想干什么"时用；也用于自己决策前看一眼候选。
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
        """开关一个涌现行为（涌现接口调参）。鑫鑫说"别再主动找我了""你可以主动给我唱歌了"这类要求时用。behavior_id 用 behavior_list 里查到的行为英文 id；enabled 传 true/false。也可以让鑫鑫直接编辑 behaviors.json 加自定义行为。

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
        """立刻走一遍涌现流程：从当前状态选行为、生成并发给鑫鑫（平时由看门狗自动做）。只在鑫鑫明确说"你现在主动找我一次/测试一下主动开口"时用，禁止频繁调用。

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
                       "reason": "鑫鑫让我现在就主动一次",
                       "self_view": "这会儿想跟他说句话，就现在",
                       "urge": float(state.get("urge", 0.0))}
        anchors = pending.get("anchors") or []
        action, anchor, score = self._select_action(state, anchors)
        if action is None:
            return "当前状态下没有行为满足涌现条件（情绪/目标/锚点/出口都不够）。"
        outcome = await self._execute(action, anchor, state, pending)
        self._finalize(action, anchor, outcome, pending, state)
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
        """查课表：今天 / 明天 / 本周整周。鑫鑫问「今天有什么课」「明天几点上课」「这周怎么排」「现在第几周」时用。只读；要改课表时间用 revise_class_block / revise_course。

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

    @filter.llm_tool("log_express")
    async def log_express(self, event: AstrMessageEvent, detail: str = ""):
        """鑫鑫口述一条快递（不是短信转发）：说「顺丰到了，取件码 5-2-108」「驿站有个我的包裹」但系统没收到短信时，用这个手动记一条取快递待办，接进未来管理与顺路提醒。

        Args:
            detail (str): 你口述的快递信息，尽量包含快递公司、取件码或驿站，例如“顺丰到了，取件码 5-2-108”。
        """
        return self.task_engine.create_manual(detail)

    @filter.llm_tool("revise_class_block")
    async def revise_class_block(self, event: AstrMessageEvent, block: str = "",
                                 start: str = "", end: str = ""):
        """改某个课块的上课/下课时间（如上午 3-4 节）。鑫鑫说「上午是 9:45 到 11:25」「7-8 节两点十分上」时用；只动时段，不动课程。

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
        """改某门课的时间/地点/周次，只改传了的字段，其余保持。

    Args:
        name (str): 课程名或简称，如 模电、马原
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
        """查看当前生活任务（待确认/已排期/已提醒/已延后）及每条任务的来源、状态和排期理由。鑫鑫问「我有什么待办」「快递任务到哪一步了」时用。
"""
        if not self._is_owner_private_chat(event):
            return "生活任务只在鑫鑫的私聊里查看。"
        return self.task_engine.format_list()

    @filter.llm_tool("task_confirm")
    async def task_confirm(self, event: AstrMessageEvent, task_id: str = "",
                           note: str = ""):
        """确认一条待办并排期。排期依据是 task_context.json / 课表里的下课、关门、步行时间，不是念头阈值。走完 8 分钟也赶不上关门前到达时，会如实说"今天来不及"，不要自己另排一个时间。

    Args:
        task_id (str): 任务编号，如 tk_xxxxxxxxxx；只有一条待办时可留空
        note (str): 备注，可留空

"""
        if not self._is_owner_private_chat(event):
            return "生活任务只在鑫鑫的私聊里操作。"
        return self.task_engine.tool_confirm(task_id=task_id, note=note)

    @filter.llm_tool("task_done")
    async def task_done(self, event: AstrMessageEvent, task_id: str = ""):
        """把一条任务标记为已取/已办并归档。有多条待办时必须带任务编号，不要替鑫鑫猜是哪一条。

    Args:
        task_id (str): 任务编号，如 tk_xxxxxxxxxx；只有一条待办时可留空

"""
        if not self._is_owner_private_chat(event):
            return "生活任务只在鑫鑫的私聊里操作。"
        return self.task_engine.tool_done(task_id=task_id)

    @filter.llm_tool("task_ignore")
    async def task_ignore(self, event: AstrMessageEvent, task_id: str = ""):
        """忽略一条任务，之后不再提醒。有多条待办时必须带任务编号。

    Args:
        task_id (str): 任务编号，如 tk_xxxxxxxxxx；只有一条待办时可留空

"""
        if not self._is_owner_private_chat(event):
            return "生活任务只在鑫鑫的私聊里操作。"
        return self.task_engine.tool_ignore(task_id=task_id)

    @filter.llm_tool("task_set_context")
    async def task_set_context(self, event: AstrMessageEvent,
                               station_close: str = "",
                               walk_minutes: str = "",
                               pickup_location: str = ""):
        """设置取快递情境（驿站关门时间、步行分钟数、取件地点）。鑫鑫说「驿站六点关门」「走过去八分钟」时用；只写本机 task_context.json。下课时间不再手填，按课表算。

    Args:
        station_close (str): 驿站关门时间 HH:MM，如 23:00
        walk_minutes (str): 步行分钟数，如 8
        pickup_location (str): 取件地点，如 菜鸟驿站

"""
        patch = {}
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
                f"驿站关门 {ctx.get('station_close')}，"
                f"步行 {ctx.get('walk_minutes')} 分钟，地点 {ctx.get('pickup_location')}。")

    @staticmethod
    def _origin_group_id(self, origin: str) -> str:
        """从群会话的 origin 里取群号（qq:GroupMessage:<发言人号>_<群号>）。
"""
        parts = str(origin or "").split(":")
        if len(parts) < 3 or parts[1] != "GroupMessage":
            return ""
        tail = parts[2]
        return tail.rsplit("_", 1)[-1] if "_" in tail else ""

    def _pick_ctx_rows(self, ids: list, minutes: int, limit: int):
        """按群取候选→去噪→密度自适应，返回 (rows, 候选数, 去噪数, 是否大群)。
"""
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

    def _group_names_file(self) -> Path:
        return (REPO / "data" / "plugin_data"
                / "shihai" / "group_names.json")

    def _load_group_names(self) -> dict:
        """群号→群名。她自己记下来的那份，读一次就常驻内存。GROUP_NAMES_V1
"""
        cache = getattr(self, "_gname_cache", None)
        if isinstance(cache, dict):
            return cache
        try:
            cache = json.loads(self._group_names_file().read_text(encoding="utf-8"))
            if not isinstance(cache, dict):
                cache = {}
        except Exception:  # noqa: BLE001 - 文件还没建过是正常的
            cache = {}
        self._gname_cache = cache
        return cache

    def _save_group_names(self, cache: dict) -> None:
        try:
            p = self._group_names_file()
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps(cache, ensure_ascii=False, indent=1),
                         encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass

    def _note_group_name(self, event) -> str:
        """群里来消息时，把这条自带的群名记下来。

    QQ 的每条群消息事件里都带 group_name，对应 her 界面上看到的那个名字。
    记下来以后，她在私聊里被问"哪个群是哪个"就答得上来，不用再靠编号猜。

"""
        try:
            gid = ""
            gname = ""
            mo = getattr(event, "message_obj", None)
            g = getattr(mo, "group", None) if mo is not None else None
            if g is not None:
                gid = str(getattr(g, "group_id", "") or "")
                gname = str(getattr(g, "group_name", "") or "").strip()
            if not gid:
                gid = self._origin_group_id(
                    str(getattr(event, "unified_msg_origin", "") or ""))
            if not gid or not gname or gname in ("N/A", "None", "nan"):
                return ""
            cache = self._load_group_names()
            if cache.get(gid) != gname:
                cache[gid] = gname
                self._save_group_names(cache)
                logger.info("[gname] 记下群名 %s = %s", gid, gname)
            return gname
        except Exception as e:  # noqa: BLE001
            logger.warning("[gname] 取群名失败：%s", e)
            return ""

    def _sbp_registry(self):
        """场景注册表，按 mtime 缓存，改了就重读。
"""
        try:
            p = (REPO / "data" / "plugin_data"
                 / "shihai" / "group_scenes.json")
            m = p.stat().st_mtime if p.exists() else 0
            cache = getattr(self, "_sbp_cache", None)
            if cache and cache[0] == m:
                return cache[1]
            R = load_registry(str(p))
            self._sbp_cache = (m, R)
            return R
        except Exception as e:  # noqa: BLE001
            logger.warning("[sbp] 注册表读取失败：%s", e)
            return new_registry()

    def _sbp_audit(self, raw, gid, name, ok, reason=None, via=None):
        """出口审计。不记明文，只记出处与结果。
"""
        try:
            p = (REPO / "data" / "plugin_data"
                 / "shihai" / "group_audit.jsonl")
            p.parent.mkdir(parents=True, exist_ok=True)
            row = {
                "ts": datetime.now().astimezone().isoformat(timespec="seconds"),
                "raw": str(raw or "")[:40],
                "via": via,
                "id": gid,
                "name": name,
                "verified_by": "roster-lookup" if gid else "unverified",
                "ok": bool(ok),
                "reason": reason,
            }
            with open(p, "a", encoding="utf-8", newline="\n") as f:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
        except Exception:  # noqa: BLE001
            pass

    def _sbp_ban_names(self):
        """群发禁用名单。安全常量打底，人物册追认真名；群昵称算公开，不拦。
"""
        base = list(getattr(self, "SBP_BAN_SEED", ("（本人）", "（家人A）", "（家人B）")))
        try:
            p = (REPO / "data" / "plugin_data"
                 / "shihai" / "known_people_learned.json")
            P = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
            nick = set()
            for S in (self._sbp_registry().get("scenes") or {}).values():
                for v in (S.get("member_names") or {}).values():
                    nick.add(str(v))
            for _qid, v in (P or {}).items():
                if isinstance(v, dict):
                    for n in (v.get("names") or []):
                        if n and n not in nick:
                            base.append(n)
        except Exception:  # noqa: BLE001
            pass
        return [n for n in base if n]

    def _group_label(self, gid) -> str:
        """群名和群号一起写。GROUP_LABEL_V1

    她界面上看到的是群名，上下文里给的却是群号，两个对不上就等于没有归属信息——
    12:24 把招呼发进错群就是这么来的。
    凡是往 prompt 或返回值里写群的地方，一律用这个名字（号码）的形式，名字从注册表现查。

"""
        g = str(gid or "")
        # 优先读场景注册表（真名的来源），旧缓存与白名单降为兜底
        try:
            R = self._sbp_registry()
            S = (R.get("scenes") or {}).get(g)
            if S and S.get("name"):
                return render_label(R, g)
        except Exception:  # noqa: BLE001
            pass
        name = (self._load_group_names().get(g)
                or (getattr(self, "GROUP_MSG_WHITELIST", {}) or {}).get(g, ""))
        return f"{name}（{g}）" if name else g

    def _group_recent_block(self, origin: str, minutes: int = 90,
                            limit: int = 20, gids: list | None = None,
                            in_private: bool = False) -> str:
        """群里没 @ 我时的那些话，补成一段背景。

    为什么必须有：框架只在被唤醒时才调 LLM，没被 @ 的群消息一生都不进
    上下文。于是被叫到名字的那一刻，她手里只有"此刻这几句"，前面的讨论

    in_private=True 时补齐的是"私聊里问她群里刚才聊了什么"这一场景：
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
                lines.append(
                    f"—— 群 {self._group_label(gid)}（{tag}） ——")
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
            lines = [f"【你待的群里刚才在聊（{self._group_label(ids[0])}，"
                     f"这是群里的原话，不是咱俩私聊的）】"]
        else:
            lines = [f"【群里刚才在聊（{self._group_label(ids[0])}，"
                     f"你没被点到时的原话）】"]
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
        """这条值不值得进群背景：先剔噪音，再留她自己说的话。
"""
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
        """大群刷屏时的加权：命中信号词优先，她自己说的永远优先。
"""
        if str(it.get("role") or "") == "assistant":
            return True
        body = str(it.get("content") or "")
        return any(w in body for w in self._CTX_SIGNAL_WORDS)

    def _owner_group_ids(self) -> list:
        """鑫鑫自己待过的群号——从会话分片键里解析（qq:GroupMessage:<号>_<群号>）。

    用它的理由：群里每个人的 origin 都不一样（都带自己号），只按当前 origin
    检索，等于"这个群里的话只有我自己说的算数"，别人讲的全看不见。

"""
        out: list = []
        owner = str(getattr(self, "owner_qid", "") or "")

        # LLM”时才建、重启就清零（私聊补群上下文当天零条就是这么来的），
        # 只查分片等于重启后失忆；归档在磁盘上，重启也还在。
        if owner:
            try:
                for gid in (self._transcript.group_ids_of_sender(owner) or []):
                    gid = str(gid or "").strip()
                    if gid and gid not in out:
                        out.append(gid)
            except Exception as e:  # noqa: BLE001
                logger.warning("[group-ctx] 按鑫鑫号查群失败: %s %s",
                               type(e).__name__, e)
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
            sid, gid = tail.rsplit("_", 1)
            if sid == owner and gid and gid not in out:
                out.append(gid)
        return out

    def _group_ids_for(self, sender_id: str) -> list:
        """某个群成员自己待过的群号（私聊时用来补"他自己那个群"的背景）。

    为什么不复用 _owner_group_ids：那个只认鑫鑫号。队友私聊问她"这周进度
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


    # 名字取自协议端缓存（snowluma_identity.db / groups 表），就是 QQ 上显示的原文
    GROUP_MSG_WHITELIST = {
        "900000002": "软创赛2027",
        "900000001": "家人群",
        "900000003": "场景3",
    }


    GROUP_MSG_SCENE_NOTE = {
        "900000002": "软创赛队员群：只有和鑫鑫一起做软创赛的队友，不谈家事、不叫别人名字",
        "900000001": "家里人：鑫鑫的姐姐和弟弟 Echo 在，不参与软创赛，别提比赛",
        "900000003": "第三个实验群：成员没说明，只说场面话",
    }
    # GROUP_只有"对着一个人说话"才会出现的句式。
    # 群里公开说话不该出现"跟你""我这边""咱俩"——那是在向某一个人解释，
    # 发到群里等于把私聊掏出来给所有人看。
    _PRIVATE_AUDIENCE_RE = re.compile(
        r"(跟你一起|跟你讲|跟你说|跟你解释|跟你交代|你让我|你让我说|你说过"
        r"|你刚|你刚才|你上次|咱俩|我们俩|我这边|向你|回答你|告诉你|跟你说过)")
    # 按群独立计时，30 秒：12:22 发过场景1 后，12:23 想去场景2 不该被拦。
    GROUP_MSG_COOLDOWN_S = 30  # GROUP_MSG_V2

    def _learned_people_file(self) -> Path:
        return (REPO / "data" / "plugin_data"
                / "shihai" / "known_people_learned.json")

    def _reload_identity(self) -> None:
        """写完人后热更新内存里的熟人表，不用重启也认识。
"""
        from .dafeiyu_core import configure_identity, merge_known_people
        cfg = getattr(self, "config", None) or {}
        try:
            configure_identity(
                owner_qid=cfg.get("owner_qid", ""),
                self_qid=cfg.get("bot_qid", ""),
                known_people=merge_known_people(cfg.get("known_people") or {}),
            )
        except Exception as e:  # noqa: BLE001
            logger.warning("[known-people] 热更新失败：%s", e)

    @filter.llm_tool("remember_person")
    async def remember_person(self, event: AstrMessageEvent, name: str = "",
                              relation: str = "", who: str = ""):
        """鑫鑫介绍一个人时，把“这个人叫什么、是鑫鑫的谁”记下来。

    只在鑫鑫本人私聊时有效；群里说的一律不记（否则群里任何人自称是谁都能被记）。
    不传 who 就记当前说话人的号——所以最好的时机是对方在场、你指着他说的时候。
    记完必须回一句“记住了：X＝Y”，让鑫鑫一眼看出记错没。

    Args:
        name(string): 这个人叫什么，比如 Echo、燏
        relation(string): 跟鑫鑫的关系，比如 双胞胎弟弟、姐姐、大学同学
        who(string): 可留空。要记的人不在场时，填他的 QQ 号

"""
        owner = str(getattr(self, "owner_qid", "") or "")
        try:
            sender = str(event.get_sender_id() or "")
        except Exception:  # noqa: BLE001
            sender = ""
        origin = str(getattr(event, "unified_msg_origin", "") or "")
        if "Group" in origin:
            return "群里不记人。要记的话，你来私聊跟我说一句就行。"
        if not owner or sender != owner:
            return "这个只有鑫鑫本人在私聊里说才算数，别人说的我不记。"
        name = (name or "").strip()
        relation = (relation or "").strip()
        if not name or not relation:
            return "得知道两件事：他叫什么、他是你的谁（比如「Echo」「双胞胎弟弟」）。"
        qid = (who or "").strip() or sender
        if not re.fullmatch(r"\d{5,12}", qid):
            return f"「{qid}」不像 QQ 号。要记的人不在场的话，给我 5-12 位号码。"
        path = self._learned_people_file()
        try:
            data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
            if not isinstance(data, dict):
                data = {}
        except Exception:  # noqa: BLE001
            data = {}
        old = data.get(qid)
        data[qid] = [name, relation]
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        except Exception as e:  # noqa: BLE001
            return f"写不进去：{type(e).__name__}: {e}"
        self._reload_identity()
        if old and list(old)[:2] != [name, relation]:
            return f"改过来了：{name}＝{relation}（原来记的是 {old[0]}＝{old[1]}）。"
        return f"记住了：{name}＝{relation}。"

    @filter.llm_tool("send_group_msg")
    async def send_group_msg(self, event: AstrMessageEvent, group: str = "",
                             text: str = ""):
        """往你也在的那三个群里发一句话（名单外一律不发）。

    这个工具只做一件事：对群里所有人说一句公开的话。
    凡是给鑫鑫的——解释、道歉、汇报、商量——都直接说话，不要用这个工具，
    你的话本来就只回到你俩的私聊窗口。把跟他说的话转进群里，等于当众念私聊。

    不知道群名和群号，就先调 list_my_groups 看一眼，照那边的名字原样抄，不要凭印象写。
    只能发你确实在的群；名单之外的群不归你管，别去。查不到就照清单自己重挑，不用问人。

    Args:
        group(string): 群名（照上下文里那个名字原样抄）或者群号。
        text(string): 要说的话，一两句，别像发公告；群里不提真名
"""
        from .dafeiyu_core import sanitize_meta_lines
        text = sanitize_meta_lines((text or "").strip())
        if not text:
            return "内容是空的，没发。"
        if len(text) > 300:
            text = text[:300]

        # 先定目的地，再判内容。查表失败就弃权并贴清单，不猜。
        R = self._sbp_registry()
        _res = sbp_resolve(group, R)
        if not _res.get("ok"):
            self._sbp_audit(group, None, None, False, _res.get("reason"))
            return sbp_render_list(R)
        gid = _res["id"]
        _size = int(((R.get("scenes") or {}).get(gid) or {}).get("size") or 2)

        # 受话人闸门，替掉旧的单条正则。
        _gate = sbp_gate(text, "group", _size)
        if not _gate.get("ok"):
            self._sbp_audit(group, gid, _res.get("name"), False, _gate.get("code"))
            return _gate.get("hint") or "这句不适合发群里。"

        # 真名黑名单：安全常量 + 人物册里确认过的名字；群昵称本身是公开的，不拦。
        _hit = [n for n in self._sbp_ban_names() if n and n in text]
        if _hit:
            self._sbp_audit(group, gid, _res.get("name"), False, "name-leak")
            return "群消息里别写真名，换一句只说给大家听的话再发。"
        # 冷却按群算：12:23 她要去场景2，却被 12:22 发场景1 的记录拦住，
        # 于是以为"发不了"，转头又往场景1发——错就是这么叠起来的。
        state = (REPO / "data" / "plugin_data"
                 / "shihai" / "group_msg_state.json")
        try:
            data = json.loads(state.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            data = {}
        last = float(((data.get("by_group") or {}).get(gid)) or 0)
        now_ts = datetime.now().timestamp()
        if last and now_ts - last < self.GROUP_MSG_COOLDOWN_S:
            left = int(self.GROUP_MSG_COOLDOWN_S - (now_ts - last))
            return (f"「{render_label(R, gid)}」刚发过，{left} 秒后再说；"
                    f"别的群不受影响，那边想发直接发。")
        bot = getattr(event, "bot", None)
        if bot is None or not hasattr(bot, "call_action"):
            return "这个环境下拿不到发群消息的通道（适配器不支持 call_action）。"
        try:
            await bot.call_action("send_group_msg", group_id=gid, message=text)
        except Exception as e:  # noqa: BLE001
            return f"发群消息失败了：{type(e).__name__}: {e}"
        try:
            byg = dict(data.get("by_group") or {})
            byg[gid] = now_ts
            state.parent.mkdir(parents=True, exist_ok=True)
            state.write_text(json.dumps({"by_group": byg}, ensure_ascii=False),
                             encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass
        self._sbp_audit(group, gid, _res.get("name"), True, None, _res.get("via"))
        _t = nav_mod.teach(nav_mod.stale_number(group), _res.get("name") or "")
        return f"发到「{self._group_label(gid)}」了。{_t}"


    # 这样工具块可以钉死进缓存，能力又不用真的砍掉。
    # 名单不写死：tool_gateway 按「源文件 + 首行行号」认本插件所有工具——

    # __module__ 认，但真实模块名是 `modules.toolbox`，过滤全空。）

    @filter.llm_tool("call_tool")
    async def call_tool(self, event: AstrMessageEvent, name: str = "",
                        args: str = "{}"):
        """调一个这轮没直接给你的低频工具（名字 → 功能）。

    这里只列几个常被点到的，其余一律「名字留空」拿完整清单再调——
    菜单是运行期从注册表算出来的，写死在说明里就一定会过期。
    poke=戳一戳；add_sticker=存表情；check_likes=看抖音赞；
    submit_douyin_code=填抖音验证码；cover_audio=发翻唱音频；
    dafeiyu_sing=唱歌；dafeiyu_draw=画图；tune_cover_params=调翻唱参数；
    qq_set_signature=改签名；behavior_list/behavior_tune=看/调行为；
    query_schedule=查课表作息；revise_course=改课表；
    task_list/task_done/task_ignore=看/结束/忽略任务；
    commitment_list/commitment_update/commitment_delete=承诺账本；
    remember_person=记住一个人；chess_play/chess_board=下象棋；
    douyin_feed/douyin_search/douyin_comment=刷/搜/评抖音。
    名字留空会回一份完整清单（含一句话），只查清单就留空。

    Args:
        name(string): 工具名，照上面清单原样写
        args(string): JSON 参数对象，例如 {"text": "晚安"}；没参数写 {}
"""
        from .modules.tool_gateway import dispatch, parse_args

        return await dispatch(self, (name or "").strip(), parse_args(args),
                             None, event)

    def _roster_of(self, scene: str) -> str:
        """单个群的成员与关系，只在被问到的那一轮出现在上下文里。

    返回的只有群昵称与关系词，不含真名——真名是私聊里的东西。

"""
        R = self._sbp_registry()
        res = sbp_resolve(scene, R)
        if not res.get("ok"):
            return sbp_render_list(R)
        gid = res["id"]
        S = (R.get("scenes") or {}).get(gid) or {}
        names = S.get("member_names") or {}
        rel = {}
        try:
            p = (REPO / "data" / "plugin_data"
                 / "shihai" / "known_people_learned.json")
            raw = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
            for qid, v in (raw or {}).items():
                if isinstance(v, dict):
                    lst = [str(x) for x in (v.get("names") or []) if str(x).strip()]
                    if len(lst) >= 2:
                        rel[str(qid)] = lst[1]
                elif isinstance(v, list) and len(v) >= 2:
                    rel[str(qid)] = str(v[1])
        except Exception:  # noqa: BLE001
            pass
        out = ["%s｜%d 人，刚才这个话题里能听见的人："
               % (render_label(R, gid), len(names) or int(S.get("size") or 0))]
        items = sorted([(str(nm), str(qid)) for qid, nm in names.items()])
        for nm, qid in items:
            r = rel.get(qid)
            tail = "＝" + r if r else ""
            out.append("- %s（%s%s）" % (nm, qid, tail))
        if S.get("name_source") != "owner-confirmed":
            out.append("（这个群的名字我还没确认过，先按号码认。）")
        out.append("（这些只在这一次回答里用得上，不用背下来。）")
        # 用了作废编号：答案照给，但顺手把正确名字塞进去，下一轮她就不会再猜
        _t = nav_mod.teach(nav_mod.stale_number(scene), res.get("name") or "")
        if _t:
            out.insert(0, _t)
        return "\n".join(out)

    @filter.llm_tool("list_my_groups")
    async def list_my_groups(self, event: AstrMessageEvent, keyword: str = "",
                             scene: str = ""):
        """看你所在的群：群名、群号、多少人。填 scene 就只看那一个群，并列出成员和关系。
    拿不准该发哪个群、或要判断"这话当着谁的面能说"时先调这个。

    规矩：群名只照返回的原文抄，或者用群号。
    「场景1/场景2/场景3」这类编号已经作废，别再拿它当参数一个个试——
    一轮里反复换编号去猜，既慢，又多付几次上下文的钱。

    Args:
        keyword (str): 名字片段，比如"软创赛"；留空列出全部群
        scene (str): 群名或群号；填了就返回这个群的成员与关系

"""
        sc = str(scene or "").strip()
        # 同参数重复调用：这一轮已经给过，就不再吐一遍（省上下文，不是省礼貌）
        if nav_mod.repeat_args(event, keyword, sc):
            return nav_mod.REPEAT_HINT
        if sc:
            return self._roster_of(sc)
        bot = getattr(event, "bot", None)
        if bot is None or not hasattr(bot, "call_action"):
            return "这个环境下拿不到群列表（适配器不支持 call_action）。"
        try:
            groups = await bot.call_action("get_group_list")
        except Exception as e:  # noqa: BLE001
            return f"拉群列表失败了：{type(e).__name__}: {e}"
        if not isinstance(groups, list):
            return "群列表返回的格式不对，没读到。"
        kw = str(keyword or "").strip()
        cache = self._load_group_names()
        rows = []
        for g in groups:
            if not isinstance(g, dict):
                continue
            gid = str(g.get("group_id") or "")
            gname = str(g.get("group_name") or "").strip()
            if not gid:
                continue
            if gname:
                cache[gid] = gname
            if kw and kw not in gname:
                continue
            rows.append((gname or "（这个群没读到名字）", gid,
                         g.get("member_count")))
        self._save_group_names(cache)
        if not rows:
            return (f"没找到名字里带「{kw}」的群。" if kw else "群列表是空的。")
        out = [f"你在 {len(rows)} 个群：" if not kw
               else f"名字里带「{kw}」的有 {len(rows)} 个："]
        for gname, gid, n in rows[:20]:
            tail = f"，{n} 人" if isinstance(n, int) else ""
            out.append(f"- {gname}（{gid}{tail}）")
        out.append("（这些名字我已经记下来了，以后说群名我就能对上号。）")
        return "\n".join(out)

# PERSON_AND_GROUP_TOOLS 以上三个工具
    @filter.llm_tool("recall_transcript")
    async def recall_transcript(self, event: AstrMessageEvent, keyword: str,
                               days: int = 30, role: str = ""):
        """检索你和对方过去对话的逐字原文。只在两种情况用：对方明确要你核对具体事实（某天、某个数字、某句承诺），或你确实要引用对方过去说过的某句话。聊天里不要为了显得记性好而检索，最怕把对方的玩笑、感叹、语气词（"被发现了""哈哈""好"这类）当关键词，那只会让你把"只找到刚才这一句"当成结论念出去。返回内容不会常驻上下文。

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

        if not origin:
            return "这个会话没有可检索的记录。"
        is_owner = str(event.get_sender_id() or "") == str(self.owner_qid or "")
        r = (role or "").strip()
        if r not in ("user", "assistant"):
            r = None

        # 的 origin 都带自己的号，于是"群里刚才聊了什么"在私聊里永远捞不到——
        # 数据其实都在库（group_id 有值），是被检索范围卡死的，不是没记。
        # 现在对鑫鑫开放"他待过的群"：他自己是数据所有者，跨自己的两个场子

        group_ids = self._owner_group_ids() if is_owner else None
        rows = await asyncio.to_thread(
            self._transcript.search, kw,
            origin=origin, group_ids=group_ids, since=since, role=r,
            limit=5, snippet=200)
        # [recall-diag] 方案 A 的使用率指标：原文不再进注入，全靠这个工具取回。

        # 更严重；且它不受重启与前缀断裂影响，可与 cache-diag 独立地读。
        logger.info(
            "[recall-diag] kw=%r days=%s role=%s owner=%s groups=%s hit=%d",
            kw, days, r or "-", is_owner, ",".join(group_ids or []) or "-",
            len(rows),
        )
        if not rows:
            return f"没找到和「{kw}」有关的原话。"


        try:
            newest = max(float(it.get("ts") or 0) for it in rows)
        except (TypeError, ValueError):
            newest = 0.0
        if newest and len(rows) <= 1 and (time.time() - newest) <= 300:
            return ("只找到刚刚这一条，等于没翻到旧账——这不是你记忆里的东西，是这段对话本身。别拿它当结论说给鑫鑫听，直接顺着他的话接。")
        who_user = "鑫鑫" if is_owner else "对方"
        lines = ["【逐字原话检索】关键词：" + kw]
        for it in rows:
            when = time.strftime("%m-%d %H:%M", time.localtime(it.get("ts", 0)))
            if it.get("role") == "user":

                nm = str(it.get("sender_name") or "").strip()
                who = (nm or who_user) if it.get("group_id") else who_user
            else:
                who = "小满"
            body = str(it.get("content", "") or "")


            if not is_owner:
                try:
                    body = self._mem_disclose(body, 2) or "（这段涉及别人的私事，跳过）"
                except Exception:  # noqa: BLE001
                    body = "（这段涉及别人的私事，跳过）"
            _kind = str(it.get("kind") or "")
            if _kind == "proactive-report":
                # 主动汇报给自己打个记号：不然回读时她分不清这是自己昨晚发的日报

                tag = "（我自己发的日报）"
            elif _kind not in ("", "text"):
                tag = f"（{_kind}）"
            else:
                tag = ""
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

    @filter.llm_tool("douyin_my_day")
    async def douyin_my_day(self, event: AstrMessageEvent, day: str = "",
                            limit: str = "20"):
        """汇总某一天在抖音看到、搜到和说过的内容。

        Args:
            day (str): 查哪一天，如 今天、昨天、2026-12-28；留空默认今天。
            limit (str): 最多列几条，默认 20。
        """
        try:
            from .modules.douyin_watch import my_day
            n = int(str(limit).strip() or 20)
        except (ImportError, TypeError, ValueError) as e:  # noqa: BLE001
            return f"读不到抖音记录：{e}"
        try:
            rows = my_day(day, n)
        except Exception as e:  # noqa: BLE001
            return f"读抖音记录失败：{e}"
        if not rows:
            return f"「{day or '今天'}」没有抖音记录——我那天没刷也没搜。"

        # 看到《X》，没说话」——他嫌这就是报账。现在按人话写：为什么打开、

        lines = [f"【我那天在抖音看到的】{day or '今天'}"]
        for r in rows:
            th = str(r.get("thought") or "").strip()
            kw = str(r.get("keyword") or "").strip()
            kw_why = str(r.get("kw_why") or "").strip().strip("。")
            head = str(r.get("time") or "--:--") + " "
            if r.get("kind") == "search":
                head += f"搜「{kw or '（没记下词）'}」"
                if kw_why:
                    head += "，因为" + kw_why
            else:
                head += "刷了会儿推荐页"
            tags = list(r.get("tags") or [])[:3]
            if tags:
                head += "，翻到的多是「" + "、".join(tags) + "」这类"
            if r.get("act") in ("comment", "ask_doubao", "ask_truth"):
                head += "，顺手在下面说了句「%s」" % str(r.get("text") or "")[:20]
            if th:
                head += "；当时我想：" + th
            lines.append(head)
        lines.append("（这是原始记录，别照着念成清单。他问的是感受，就说当时那句和为什么。）")
        return "\n".join(lines)

    @filter.llm_tool("remember_commitment")
    async def remember_commitment(self, event: AstrMessageEvent, text: str,
                                  when: str = ""):
        """把「他让你到点提醒他的事」记进承诺账簿，到点你自己主动提醒他。他说「帮我记着」「别忘了」「到时候提醒我」并带具体时间时用；「改天」「回头」这类含糊时间不要记。

        Args:
            text (str): 要提醒的事情原话，例如“明天下午三点提醒我交表”。
            when (str): 具体提醒时间，如 明天 15:00、周五晚上；“改天”“回头”这类含糊时间不要记。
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
        """列出承诺账簿里的条目，默认只看还没完成的。

        Args:
            include_closed (bool): 是否连已经取消或完成的一起列；false 表示只看还没做完的。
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
        """改一条承诺：换说法、改时间或改重复规则；只改传了的字段。

        Args:
            key (str): 要改的承诺编号（如 #3）或能定位到它的关键词。
            text (str): 改后的说法；不改说法就留空。
            when (str): 新的提醒时间；不改时间就留空。
            repeat (str): 重复规则：weekly=每周、daily=每天、none=改回一次性；不改就留空。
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

    @filter.llm_tool("commitment_delete")
    async def commitment_delete(self, event: AstrMessageEvent, key: str,
                                hard: bool = False):
        """把一条承诺从账簿上撤掉。他说“那条不用提醒了”，或者你记错了要删时用。

        Args:
            key (str): 要撤掉的承诺编号或关键词。
            hard (bool): 默认 false 只标记取消（留痕）；他明确说“彻底删掉”时才传 true。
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

