"""识海记忆运行时（v2 链路，唯一记忆链路）。

旧链路（消息入队 → 攒批 LLM 抽取 → memory.json → 按 (weight, ts) 注入）已删除。
现在全部走本文件内的 ``MemoryV2`` 三层记忆（存储引擎已从 modules/memory_v2.py 并入）：

- 工作记忆：AstrBot 会话上下文（不归本模块管）
- 事实层 fact.json：稳定身份/关系/约定，慢衰减；来自运行时 LLM 固结 + 迁移
- 情景层 event_snapshot.json：带情绪峰值的事件摘要；冻结挂在心智 ODE 峰值上

链路：
    写（被动）：memory_observe 把用户消息存进滚动缓冲（原文快照）
    → 行为层看门狗每轮调 memory_watch(state)
    → 检测情绪跳变（|de/dt| 尖峰）或念头峰值（urge ≥ 2.0）
    → MemoryV2.on_ode_peak 同步冻结 pending 事件
    → 异步任务调一次 LLM：事件摘要 + 事实三元组 → commit_pending + add_fact
    读（被动）：memory_inject 在每次 LLM 请求前 recall(用户消息) → prompt 拼装
    命令/Web：/记忆 /记住 /忘掉 /清空记忆 + suite Web API，全部直写 v2

峰值量纲说明：EPS_DE_DT=0.30 的单位是 h⁻¹。核心插件
observe_user_text 每条消息按 12 分钟持续刺激积分（emotion.step(e, s_ext, s_int, 0.2)），
单条消息的 Δe ≈ 0.01~0.05，落在 20s 看门狗窗口里折算 de/dt ≈ 2~9 h⁻¹；
而无刺激的连续衰减只有 |de/dt| = e/τ ≤ 0.5 h⁻¹。因此这里用可配置尖峰阈值
``de_dt_spike``（默认 2.0 h⁻¹，≈ 单窗 Δe≥0.011）来判定"情绪显著跳变"，
比常数 0.30 更严——按 0.30 执行会把每条非中性消息都冻结成事件。
"""

from __future__ import annotations
try:
    from .._paths import REPO
except ImportError:  # 直接以 modules 为顶层包运行（CLI/自测）
    from _paths import REPO

import asyncio
import hashlib
import json
import math
import os
import re
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

from astrbot import logger
from astrbot.api.event import AstrMessageEvent, filter
from astrbot.api.message_components import Plain

try:  # 情绪相对基线：e 绝对值常年 0.04，判断"此刻是否不一样"必须看历史
    from .emotion_baseline import EmotionBaseline
except ImportError:  # pragma: no cover - 兼容被当脚本直接跑
    EmotionBaseline = None  # type: ignore

from .base import SuiteBase, to_int
from . import quiet_hours as _qh
from .query_classifier import needs_timeline

# ψ（大五人格）的权威文件由 shihai_psyche 写在 plugin_data/shihai/。
# behavior 侧拿不到 ψ，只读这一个文件；O 是月级慢变量，30 秒节流一次即可。
_PSI_PATH = (REPO / "data"
             / "plugin_data" / "shihai" / "psyche_state.json")
_PSI_CACHE = {"ts": 0.0, "psi": {}}


# =============================================================================
# 为什么合并：两份文件是同一个子系统的两层，memory_v2 只被本文件 import，
# 单独存在等于把「存储」和「拼 prompt」拆成两个入口；名字里带 v2 也让目录
# 看不出架构。合并后一个文件就是一条记忆链路：
# 事实层 fact.json 稳定身份/关系/约定，半衰期 15 天，核心 90 天
# 情景层 event_snapshot 带情绪峰值的事件摘要，冻结挂在心智 ODE 峰上，30 天
# 时间约定：落盘只记权重与 last_update_ts，每次 tick 按 Δt 小时乘 exp(-αΔt)，
# 10min / 30min / 60min 步长得到同一条曲线，与步长无关。
# --backfill-imp 回填重要度
# --degrade-legacy 存量原文兜底事件重算（会整库 save，先停 AstrBot）
# =============================================================================

# 参数
def _alpha_from_half_life(days: float) -> float:
    """α = ln2 / (半衰期·24h)，单位 h^-1。按"半衰期"标定，比写日衰减率直观。
"""
    return math.log(2.0) / (float(days) * 24.0)


# 分桶标定（长期陪伴口径，不是短期工作记忆）：
# 事实 15 天 —— 半个月不提就淡出（"上周末说的事这周三还想得起，但一个月前的细枝末节可以糊")
# 事件 30 天 —— 带情境，比纯事实更耐久
# 核心 90 天 —— 高光/深度绑定情绪的那类，季度级
ALPHA_FACT_NORMAL = _alpha_from_half_life(15)   # ≈ 1.93e-3 h^-1
ALPHA_FACT_CORE = _alpha_from_half_life(90)     # ≈ 3.21e-4 h^-1
ALPHA_EVENT = _alpha_from_half_life(30)         # ≈ 9.63e-4 h^-1

EPS_DE_DT = 0.30              # |de/dt| 情绪拐点阈值
U_PEAK_THRESH = 2.0            # 念头局部峰值（低于行为阈值 2.1）
CONFLICT_GAP_LOCK = 0.30       # 权重差超过此值进入倾向锁定
CONFLICT_GAP_UNLOCK = 0.15     # 权重差回落到此值以内解锁
LOCK_BOOST_SCALE = 0.5         # 锁定后落后事实抬权倍率
LOCK_SECONDS = 7 * 86400       # 倾向锁定观察窗

# 检索预算（ 省 Token：可在插件配置 memory.fact_top_n / event_top_n /
# event_content_max 覆盖）。旧值 4/3/220 每轮注入约 900 字，压到 3/2/120 后约 400 字。
FACT_TOP_N = 3
EVENT_TOP_N = 2
EVENT_CONTENT_MAX = 120
# 召回门槛：得分低于门槛的记忆不进提示词（无关旧闻不占预算）。
# 事实分 = 相关重合×2 + 权重×0.6 + 核心 0.15 + imp×0.35
# 事件分 = 相关重合×2 + 激活×0.8 + 0.10 + imp×0.35
MIN_FACT_SCORE = 0.30
MIN_EVENT_SCORE = 0.35
# 重要度调制：imp 由固结 LLM 自评直接生效（规则仅兜底，不做 max）。
# 生效点：λ_eff = λ/(1+IMP_BETA·imp) 衰减 + 检索排序 +0.35·imp。
# 默认 0.0 = 尚未评分不调制（存量数据加载后寿命不变，等固结/回填再产生区分度）。
IMP_BETA = 2.0
# 艾宾浩斯稳定度 S（R = e^{-Δt/S}）：λ_eff = λ_base / S。
# 所以同一件老事被翻出来多少次都一样快忘——复习（Recall）不会让曲线变平。
# S = (1+β·imp)·(1+α_E·E_v)·(1+β_N·N_recall)：
# E_v 事件取 peak_u（冻结时的冲动峰值），事实用 imp 代理；
# N_recall 每被召回一次 +1（上限 max，防止无限加固成僵尸记忆）。
STAB_EMO_ALPHA = 2.0
STAB_RECALL_BETA = 1.5
STAB_RECALL_MAX = 12
# 复习计分的防作弊门槛（间隔重复）：
# 1) 只在"核心实体真的有重合"时才算复习——"吃了吗"这种废话召回不算；
# 2) 同一件事 24h 内被连问三次也只算一次复习，真正的复习必须跨时间窗。
RECALL_MIN_OVERLAP = 2
RECALL_MIN_GAP = 24 * 3600
# 事件落盘截断上限（保细节；注入时才按 memory.event_content_max 截短）
EVENT_STORE_MAX = 220
# 事件摘要质量闸阈值：含换行 / 以「鑫鑫：」「小满：」（旧转写的「鑫鑫：」「我：」）开头的原文
# → degraded（可检索但不进注入）。阈值与固结 prompt 的「不超过100字」契约对齐；
# 定在 80 会把 85~100 字的合格摘要一起误伤成"不进注入"。
EVENT_DEGRADE_MAX = 100

# 转写原文的说话人前缀（新旧称呼都算原文，避免改名后旧条目漏进注入）
DIALOGUE_PREFIXES = ("鑫鑫：", "小满：", "鑫鑫：", "我：")

# 事件检索里 a（freeze_peak 冻结的峰值，只降不升）的权重。
# 0.8 时旧事件靠 a=1.0 拿到 ~0.9 的底分，任何 query 都进 top_n；
# 压到 0.35 后字面重合主导，"日子"改由 timeline 兜底。
EVENT_A_WEIGHT = 0.35
# 时间线注入：最近多少天（与 memory.TIMELINE_TIERS 的最后一档对齐：近半月）
TIMELINE_DAYS = 15
# 无价值事件的归档阈值：超过这么多天、又永远进不了注入的（degraded 且无 summary，
# 或 imp 极低且几乎没被激活过），从可注入池移出去，落到 event_archive.json。
# 只归档、不物理删除——原文还在 messages.db，这里只是让它不再参与检索与遍历。
EVENT_PRUNE_DAYS = 15
# 归档的艾宾浩斯判据：保持率 R 跌破这个比例 = 这条已经想不起来了
EVENT_PRUNE_RETENTION = 0.35


def is_degraded_content(content: str) -> bool:
    """原文兜底/超长摘要判定：在线固结与 --degrade-legacy 共用同一口径。
"""
    c = str(content or "")
    return (
        "\n" in c
        or len(c) > EVENT_DEGRADE_MAX
        or c.lstrip().startswith(DIALOGUE_PREFIXES)
    )


def is_raw_transcript(content: str) -> bool:
    """真正的原文兜底：多行，或带说话人前缀。

    · is_degraded_content 保留"超长"判据，用于检索标记 / 归档判据
    （degraded 且无 summary 的事件 15 天后进 event_archive）——它是个
    "值不值得长期占位"的判据，不必等于"能不能进注入"。
    · 注入侧只该拦真正的原文：一段 169~220 字的单行固结摘要是有内容的
    日记，按预算裁到 event_max 就能用；整条丢掉会让这批事件永远进不了
    105 条（换行/前缀的 276 条本来就是原文，仍应拦）。

"""
    c = str(content or "")
    return bool("\n" in c or c.lstrip().startswith(DIALOGUE_PREFIXES))


def _now() -> int:
    return int(time.time())


def exp_decay(value: float, alpha: float, delta_hours: float) -> float:
    """w(t+Δt) = w(t) * exp(-α·Δt)，Δt 单位为小时。
"""
    if delta_hours <= 0:
        return float(value)
    return float(value) * math.exp(-float(alpha) * float(delta_hours))


def grams(text: str) -> set[str]:
    """零依赖字符二元组，和现有 memory.py 的粗相关度保持一致。
"""
    clean = re.sub(r"[^\u4e00-\u9fffA-Za-z0-9]", "", str(text or ""))
    if len(clean) < 2:
        return {clean} if clean else set()
    return {clean[i:i + 2] for i in range(len(clean) - 1)}


# 召回准入闸
# 原打分把"相关度"（字面重合）和"显著性"（weight / a / imp / 核心标记）
# 加进同一个分数，min_score 门槛于是分不清"相关但低权重"和"高权重但无关"。
# 再加上 grams 不剔虚词，"什么 / 知道 / 为什 / 怎么"这类高频虚词二元组
# 同样算一次命中，一条只撞上虚词的老事件也能靠 a=1.0 的底分（0.35+0.10）
# 越过 0.35 门槛，被当成"这件事"讲出来——表现就是记混。
# 设计（只在检索层做，不动提示词、不动衰减、不动存储）：
# 1) content_grams：剔除虚词/疑问词二元组，准入闸只用内容二元组；
# grams 原样保留，复习计数、排序重合等其它口径不受影响。
# 2) admit 谓词先于 top_n 切片过滤：非豁免项必须有内容二元组命中，
# 且命中占查询内容二元组的比例 ≥ recall_gate_min_ratio（默认 0.25）；
# 查询很短（≤4 个内容二元组）时放宽到 ≥1；查询没有内容二元组时不设闸。
# 3) 豁免口径与现有注入闸一致：核心事实 / imp≥0.8 / 近 12h 事件，
# 零重合也准入（"记最近的事"优先于字面重合）。
# 4) 显著性底分不参与准入闸，只参与排序；排序、门槛、timeline 兜底、

# 整词停用表（与 shihai/mind/graph.py 同源；记忆层不跨插件 import，各持一份）。
_STOP_WORDS: tuple[str, ...] = (
    "已经", "正在", "一下", "没有", "是不是", "现在", "什么时候", "怎么", "为什么",
    "这样", "那样", "自己", "东西", "事情", "感觉", "觉得", "知道",
    "出来", "起来", "过来", "下去", "上来", "回去", "有些", "一点", "非常",
    "真的", "直接", "今天", "明天", "昨天", "刚才", "等等", "而且", "或者", "除了",
    "时间", "剩下", "注意", "记得", "之后", "以前", "以后", "上次", "刚刚", "其实",
    "应该", "可能", "需要", "开始", "最后", "问题", "地方", "工作",
    "内容", "消息", "状态", "参数", "配置", "主动", "回复", "请求", "适合", "有趣",
    "黄脸", "语音", "重新", "只是", "还有", "而是", "对话", "聊天", "记录",
    "系统", "框架", "模型", "提示", "工具", "调用", "功能", "插件", "服务", "账号",
    "主人", "日志", "测试",
    "明早", "明晚", "明日", "今早", "今晚", "昨晚", "待会", "回头", "下次", "改天",
    "周末", "等会儿",
)

# 单字虚词：二元组两侧都是虚词时才判为噪声（混合二元组如"学会"保留）。
_FILLER_CHARS = set(
    "的了是我你他她它也都就还又再很太最不没有在和与跟把被让给对从向到"
    "上下里个这那哪谁什么怎么会吗呢吧啊呀哦嗯一下来过着得地非事情西感觉得"
    "知道记得现在为"
)


def content_grams(text: str) -> set[str]:
    """剔除虚词/疑问词二元组后的内容二元组集合。

    准入闸只拿这个集合算重合；grams 的全量二元组仍用于排序与复习计数。

"""
    out: set[str] = set()
    for g in grams(text):
        if g in _STOP_WORDS:
            continue
        if len(g) == 2 and all(c in _FILLER_CHARS for c in g):
            continue
        out.add(g)
    return out


def _persp_prefix(item) -> str:
    """注入行前缀：别人的事必须有对象标记。
"""
    label = owner_label(getattr(item, "owner", "owner"))
    if (not label) and str(getattr(item, "perspective", "self") or "self") == "other":
        return "[他人的事] "
    return label


# 冲突聚类：H1 的先决条件之一——先把"同一事实两种说法"排掉，否则错投率里会
# 混进"记忆本身自相矛盾"这个混淆变量。
# cluster_key = owner | normalize_subject(subject) | predicate
# 单值谓词（名字/生日/性别…）同键互斥，走 _apply_conflict 的权重博弈；
# 多值谓词（喜欢/去过/会做…）不聚类，否则"喜欢猫"会把"喜欢狗"判成冲突，
# 退化成"只记得最后一条"的新漂移。不在多值清单里的谓词默认按单值（宁错杀）。
_PREDICATE_MULTI = (
    "喜欢", "爱", "讨厌", "兴趣", "爱好", "擅长", "会", "去过", "做过",
    "玩过", "看过", "听过", "收藏", "拥有", "计划", "想要", "在学",
)
_SUBJECT_SELF_ALIAS = ("鑫鑫", "鑫鑫", "用户", "我", "自己", "小满")


def predicate_cardinality(predicate: str) -> str:
    """single（互斥，同键只留权重领先的一条）/ multi（可并存，不聚类）。
"""
    p = str(predicate or "").strip()
    if not p:
        return "single"
    return "multi" if any(k in p for k in _PREDICATE_MULTI) else "single"


def normalize_subject(subject: str, owner: str = "owner") -> str:
    """把"鑫鑫/鑫鑫/用户/我"这类同一人的不同写法归一到 <self>。

    非鑫鑫层（qq:/group:）的 subject 本身就是号码，原样小写保留；簇键里还带了
    owner 前缀，所以"别人说我叫 X"不会被并进鑫鑫的那条簇。

"""
    s = str(subject or "").strip()
    if str(owner or "owner") == "owner":
        if s in _SUBJECT_SELF_ALIAS:
            return "<self>"
        return s.lower()
    return s.lower()


def cluster_key(subject: str, predicate: str, owner: str = "owner") -> Optional[str]:
    """生成冲突簇键；多值谓词或空谓词返回 None（不参与互斥）。
"""
    p = str(predicate or "").strip()
    if not p or predicate_cardinality(p) == "multi":
        return None
    return f"{str(owner or 'owner')}|{normalize_subject(subject, owner)}|{p}"


def owner_label(owner: str) -> str:
    """注入行的归属前缀。owner 层不加前缀（默认就是鑫鑫/共同经历）。
"""
    o = str(owner or "owner")
    if o == "owner":
        return ""
    if o.startswith("qq:"):
        return "[QQ%s] " % o[3:]
    if o.startswith("group:"):
        return "[群%s] " % o[6:]
    return "[%s] " % o


# Schema
@dataclass
class FactItem:
    fact_id: str
    subject: str
    predicate: str
    obj: str
    # 归属层（v5）：owner=鑫鑫/全局层，qq:<号>=该号个人层，group:<群号>=群层。
    # 存量条目没有这个字段时按 owner 载入 —— 老库继续当"鑫鑫的记忆"共享。
    owner: str = "owner"
    # 视角标记：self=自己的经历 / other=别人的事。
    # other 条目注入时必须带对象前缀 [QQ…]，由 owner_label 负责。
    perspective: str = "self"
    weight: float = 0.5
    decay_factor: float = 0.992
    expire_at: int = 0
    last_update_ts: int = 0
    conflict_group: Optional[str] = None
    invariant_bind: List[str] = field(default_factory=list)
    source_doc_id: Optional[str] = None
    is_core: bool = False
    lock_until_ts: int = 0
    lead_margin: float = 0.0
    imp: float = 0.0              # LLM 自评重要度（0-1，一位小数）；0.0=尚未评分不调制
    recalls: int = 0              # 被重新想起的次数（复习效应：N 越大 S 越大，衰减越慢）
    last_recall_ts: int = 0       # 上一次算作"复习"的时间（防同一轮里连问三次刷分）
    # 涉及对象（v6）：这条记忆是在跟谁说话时产生的 —— **落库时记下，不靠事后抽**。
    # 它是结构字段、模型看不到 schema，所以不会污染记忆文本（与"往 content 塞前缀"相反）。
    # 存量 461 条没有它（source_doc_id 都是 v1memory，查不出对话对象）→ 保持空，
    # scope 默认 private：推不出的就不对外，比按 owner 推定成 shared 安全得多。
    involved: List[str] = field(default_factory=list)
    # 可见范围：private（默认，不对外）/ shared（对 involved 里的对象可见）/ public（公共知识）
    scope: str = "private"
    # 纠错回写：用户明确说"不对/记错了/不是这样的"时打标。
    # 打标后权重永久降为 0.05（不是删除，留痕可追溯），检索时大幅降权。
    # 解决"屡教不改"：旧错误事实不再和新事实竞争。
    invalidated: bool = False
    invalidated_reason: str = ""
    invalidated_ts: int = 0          # 纠错时间
    # 时间本体：event_time = 事件发生时间（"昨天考试"的昨天），
    # utterance_time = 话语发生时间（created_ts），valid_until = 有效期。
    # 检索前做硬性时间门控：过期的直接过滤，不再靠向量相似度猜时间。
    event_time: int = 0              # 事件发生时间戳（0 = 不知道/不确定）
    valid_until: int = 0             # 有效期截止时间戳（0 = 永久有效）

    # 注入时按 half_life_fact_days 衰减，d 越低这条只留主干、越容易被截短。
    # recall_conf = 最近一次召回的可信度 q（证据量 /（证据+推断）的近似），
    # 低于 conf_warn_below 时注入里标「记不太清」——只标注，不删条目。
    detail: float = 1.0
    recall_conf: float = 1.0

    def stability(self) -> float:
        """艾宾浩斯 S = (1+β·imp)·(1+β_N·N_recall)。

    事实没有独立情绪强度字段，imp 就是它的"有多重"，所以不再重复乘 E_v。

"""
        imp = min(1.0, max(0.0, float(self.imp or 0)))
        n = min(STAB_RECALL_MAX, max(0, int(self.recalls or 0)))
        return (1.0 + IMP_BETA * imp) * (1.0 + STAB_RECALL_BETA * n)

    def retention(self, now_ts: int) -> float:
        """保持率 R = e^{-Δt/S}（归档判据：R 跌破阈值 = 这条已经想不起来了）。
"""
        last = int(self.last_update_ts or now_ts)
        dt_h = max(0.0, (now_ts - last) / 3600.0)
        alpha = ALPHA_FACT_CORE if self.is_core else ALPHA_FACT_NORMAL
        return math.exp(-(alpha / self.stability()) * dt_h)

    def decay_to(self, now_ts: int) -> None:
        if not self.last_update_ts:
            self.last_update_ts = now_ts
            return
        dt_h = max(0.0, (now_ts - self.last_update_ts) / 3600.0)
        alpha = ALPHA_FACT_CORE if self.is_core else ALPHA_FACT_NORMAL
        # λ_eff = λ/S：imp 越重、被想起越多次，S 越大，忘得越慢
        alpha = alpha / self.stability()
        self.weight = exp_decay(self.weight, alpha, dt_h)
        self.last_update_ts = now_ts


@dataclass
class EventItem:
    node_id: str
    status: str = "pending"       # pending -> committed
    frozen_at: int = 0
    ts: int = 0
    content: str = ""
    owner: str = "owner"          # 归属层，口径同 FactItem
    perspective: str = "self"     # 视角标记，口径同 FactItem
    a: float = 0.0
    decay_factor: float = 0.996
    expire_at: int = 0
    de_dt: float = 0.0
    peak_u: float = 0.0
    doc_id: Optional[str] = None
    # 方案 A：指向 transcript.db 中同一轮的逐字原文（turn_id），需要时回查
    transcript_turn_id: Optional[str] = None
    emotion_tag: Optional[str] = None
    edge_kw: List[str] = field(default_factory=list)
    edge_emotion: List[str] = field(default_factory=list)
    last_update_ts: int = 0
    imp: float = 0.0              # LLM 自评重要度（0-1，一位小数）；0.0=尚未评分不调制
    degraded: bool = False        # 质量闸：原文兜底/超长摘要 → 可检索但不进注入
    summary: str = ""             # 时间线用的一句话压缩（原文保留在 content，不动它）
                                  # 有 summary 的 degraded 事件可以进时间线
    recalls: int = 0              # 被重新想起的次数（复习效应）
    last_recall_ts: int = 0       # 上一次算作"复习"的时间
    # 纠错回写：用户明确说"不对/记错了"时打标。
    # 打标后激活 a 永久降为 0.05，检索时大幅降权。
    invalidated: bool = False
    invalidated_reason: str = ""
    invalidated_ts: int = 0
    # 时间本体：event_time = 事件发生时间，ts = 话语发生时间（冻结时间）。
    # 比如"昨天考试"：event_time 是昨天，ts 是今天用户说这句话的时间。
    # 检索时按 event_time 排序，不按 ts。
    event_time: int = 0              # 事件发生时间戳（0 = 与 ts 相同）

    # 按 half_life_event_days 衰减（事件比事实忘得快）；recall_conf 口径同上。
    detail: float = 1.0
    recall_conf: float = 1.0

    def stability(self) -> float:
        """艾宾浩斯 S = (1+β·imp)·(1+α_E·E_v)·(1+β_N·N_recall)。

    E_v 用 peak_u（冻结那一刻的冲动峰值）：吵架、崩溃这类峰值高的事件
    S 天然更大，隔很久也还带着温度；平静的日常峰值低，忘得快。

"""
        imp = min(1.0, max(0.0, float(self.imp or 0)))
        e_v = min(1.0, max(0.0, float(self.peak_u or 0)))
        n = min(STAB_RECALL_MAX, max(0, int(self.recalls or 0)))
        return ((1.0 + IMP_BETA * imp)
                * (1.0 + STAB_EMO_ALPHA * e_v)
                * (1.0 + STAB_RECALL_BETA * n))

    def retention(self, now_ts: int) -> float:
        """保持率 R = e^{-Δt/S}（归档判据）。
"""
        last = int(self.last_update_ts or now_ts)
        dt_h = max(0.0, (now_ts - last) / 3600.0)
        return math.exp(-(ALPHA_EVENT / self.stability()) * dt_h)

    def decay_to(self, now_ts: int) -> None:
        if not self.last_update_ts:
            self.last_update_ts = now_ts
            return
        dt_h = max(0.0, (now_ts - self.last_update_ts) / 3600.0)
        # λ_eff = λ/S
        alpha = ALPHA_EVENT / self.stability()
        self.a = exp_decay(self.a, alpha, dt_h)
        self.last_update_ts = now_ts


# 存储
class _JsonStore:
    def __init__(self, path: Path):
        self.path = Path(path)

    def load(self) -> List[dict[str, Any]]:
        if not self.path.exists():
            return []
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            return raw if isinstance(raw, list) else []
        except Exception:
            return []

    def save(self, rows: Iterable[dict[str, Any]]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        tmp.write_text(
            json.dumps(list(rows), ensure_ascii=False, indent=1),
            encoding="utf-8",
        )
        os.replace(tmp, self.path)


class FactBank:
    """事实层：稳定事实、冲突博弈、倾向锁定、慢衰减。
"""

    def __init__(self, path: Path):
        self.store = _JsonStore(path)
        self.items: Dict[str, FactItem] = {}
        for row in self.store.load():
            try:
                self.items[row["fact_id"]] = FactItem(**row)
            except TypeError:
                continue

    def save(self) -> None:
        self.store.save(asdict(v) for v in self.items.values())

    def tick(self, now_ts: Optional[int] = None) -> None:
        now_ts = now_ts or _now()
        for it in self.items.values():
            it.decay_to(now_ts)
        self.save()

    def add(self, item: FactItem, save: bool = True) -> Tuple[str, bool]:
        """写入或合并。返回 (fact_id, 是否新增)。save=False 供批量写入路径使用。
"""
        item.weight = min(max(float(item.weight), 0.0), 1.0)
        item.last_update_ts = item.last_update_ts or _now()
        old = self._find_similar(item)
        if old is not None:
            old.weight = min(1.0, old.weight + 0.10)
            old.last_update_ts = item.last_update_ts
            if save:
                self.save()
            return old.fact_id, False
        self.items[item.fact_id] = item
        self._apply_conflict(item)
        if save:
            self.save()
        return item.fact_id, True

    def backfill_conflict_groups(self) -> int:
        """给存量条目补冲突簇键（只写标签，不动权重、不触发博弈）。

    存量 461 条都没有簇键；不补的话，新写的"生日"要等第二条新事实才成簇，
    老的那条永远进不了博弈。补标签是幂等的：已有簇键的条目原样跳过。

"""
        n = 0
        for it in self.items.values():
            if it.conflict_group:
                continue
            key = cluster_key(it.subject, it.predicate, it.owner)
            if key:
                it.conflict_group = key
                n += 1
        return n

    def _find_similar(self, new: FactItem) -> Optional[FactItem]:
        key = f"{new.subject}|{new.predicate}|{new.obj}"
        for old in self.items.values():
            # 归属不同的两条事实即使字面一样也不能合并，否则"别人说的"
            # 会被并进鑫鑫那条，再被注入回鑫鑫的对话（认错人的根因之一）。
            if str(old.owner) != str(new.owner):
                continue
            old_key = f"{old.subject}|{old.predicate}|{old.obj}"
            if key == old_key:
                return old
            if new.conflict_group and old.conflict_group == new.conflict_group:
                # 同一冲突组且 object 高度重合，视为同一事实的不同版本
                if new.obj in old.obj or old.obj in new.obj:
                    return old
        return None

    def _apply_conflict(self, new: FactItem) -> None:
        """冲突组内的权重博弈，带倾向锁定，避免人格在两条事实间抽搐。
"""
        if not new.conflict_group:
            return
        group = [x for x in self.items.values() if x.conflict_group == new.conflict_group]
        if len(group) < 2:
            return

        for old in group:
            if old.fact_id != new.fact_id:
                old.weight = max(0.0, old.weight * 0.8)
        new.weight = min(new.weight, 0.45)
        self._recompute_lock(group)

    def _recompute_lock(self, group: List[FactItem]) -> None:
        """按当前权重差重算锁定；差距回到 UNLOCK 内就解锁。
"""
        if len(group) < 2:
            return
        leader, second = sorted(group, key=lambda x: x.weight, reverse=True)[:2]
        gap = max(0.0, leader.weight - second.weight)
        leader.lead_margin = gap
        if gap >= CONFLICT_GAP_LOCK:
            second.lock_until_ts = _now() + LOCK_SECONDS
        elif gap <= CONFLICT_GAP_UNLOCK:
            for it in group:
                it.lock_until_ts = 0

    def boost(self, fact_id: str, delta: float = 0.08, now_ts: Optional[int] = None,
              save: bool = True) -> None:
        now_ts = now_ts or _now()
        it = self.items.get(fact_id)
        if it is None:
            return
        if it.lock_until_ts > now_ts:
            delta *= LOCK_BOOST_SCALE
        it.weight = min(1.0, it.weight + delta)
        it.last_update_ts = now_ts
        if it.conflict_group:
            group = [x for x in self.items.values() if x.conflict_group == it.conflict_group]
            self._recompute_lock(group)
        if save:
            self.save()

    def invalidate_by_text(self, text: str, owner: str = "owner",
                            reason: str = "") -> List[str]:
        """纠错回写：用户说"不对/记错了/不是这样的"时，找到匹配的记忆打标。

    返回被打标的 fact_id 列表。打标后权重永久降权到 5%，不再和新事实竞争。

"""
        if not text or len(text) < 2:
            return []
        q = grams(text)
        now_ts = _now()
        hit_ids = []
        for it in self.items.values():
            if it.invalidated:
                continue
            if str(it.owner) != str(owner):
                continue
            item_text = f"{it.subject}{it.predicate}{it.obj}"
            overlap = len(q & grams(item_text))
            # 至少有 2 个二元组重合才算匹配（"吃了吗"这种废话不算）
            if overlap >= 2:
                it.invalidated = True
                it.invalidated_reason = reason or text[:50]
                it.invalidated_ts = now_ts
                it.weight = 0.05  # 永久降权，但不删除
                hit_ids.append(it.fact_id)
        if hit_ids:
            self.save()
        return hit_ids

    def retrieve(self, query: str, top_n: int = FACT_TOP_N,
                 min_score: float = 0.0,
                 use_dynamics: bool = True,
                 owners: Optional[List[str]] = None,
                 admit: Optional[Any] = None) -> List[FactItem]:
        """事实层检索：相关度优先，权重兜底；核心事实只在小名额里保留。
    min_score：召回门槛（低于门槛不进提示词，省 Token）。
    imp 以乘性参与排序（与相关度耦合，不再是常数奖励）。
    use_dynamics=False 时退化为纯字面重合排序（消融 B/C 组对照）。
    admit：相关性准入谓词，先于 top_n 切片过滤；None = 不设闸。

"""
        q = grams(query)

        def score(it: FactItem) -> float:
            text = f"{it.subject}{it.predicate}{it.obj}"
            overlap = len(q & grams(text)) if q else 0
            if not use_dynamics:
                # 消融对照：去掉 weight / is_core / imp 全部动力学项，
                # 只按字面重合排序 —— 等价于"普通 RAG"基线。
                return overlap * 2.0
            # 纠错回写：invalidated 的事实永久降权到 5%，不再和新事实竞争
            # 但不完全删除——留痕可追溯，防止"删了又忘了"。
            inv_penalty = 0.05 if it.invalidated else 1.0
            # 乘性微调（0.8+0.2·imp）：未评分 0.8 折、评过"闲聊" 0.84 折——
            # "没打分"不能比"判为闲聊"更惨；同时这是温和调制，不会把
            # MIN_*_SCORE 门槛悄悄收紧一截（0.6+0.4·imp 时事实门槛 0.30→w≥0.83）。
            base = overlap * 2.0 + it.weight * 0.6 + (0.15 if it.is_core else 0.0)
            return base * (0.8 + 0.2 * min(1.0, max(0.0, it.imp))) * inv_penalty

        pool = self.items.values()
        if owners:
            allow = set(str(o) for o in owners)
            pool = [it for it in pool if str(it.owner) in allow]
        # 时间门控：valid_until 过期的事实直接过滤，不参与检索。
        # 比如"明天考试"明天过了就自动失效，不再被当成"明天要考试"。
        now_ts = _now()
        pool = [it for it in pool if not it.valid_until or it.valid_until > now_ts]
        # 相关性准入闸：先过内容重合这一关，再参与排序和 top_n 切片。
        if admit is not None:
            pool = [it for it in pool if admit(it)]
        rows = sorted(pool, key=score, reverse=True)[: max(1, top_n)]
        out = [it for it in rows if score(it) >= float(min_score)]
        # 复习效应（带两条防作弊）：核心实体重合 ≥2 个二元组、且距上次复习
        # 已过 24h，才让 S 涨一档。只动 recalls / last_recall_ts，不动 weight。
        now_ts = _now()
        for it in out:
            overlap = len(q & grams(f"{it.subject}{it.predicate}{it.obj}")) if q else 0
            if overlap < RECALL_MIN_OVERLAP:
                continue
            if now_ts - int(it.last_recall_ts or 0) < RECALL_MIN_GAP:
                continue
            it.recalls = min(STAB_RECALL_MAX, int(it.recalls or 0) + 1)
            it.last_recall_ts = now_ts
            it.last_update_ts = now_ts
        return out


class EventBank:
    """情景层：双阶段固结、事件优先检索、原文指针。
"""

    def __init__(self, path: Path):
        self.store = _JsonStore(path)
        # 归档区：无价值的老事件移到这里（只移不删），检索/时间线不再遍历
        self.archive = _JsonStore(Path(path).with_name("event_archive.json"))
        self._last_sweep: int = 0
        self.items: Dict[str, EventItem] = {}
        for row in self.store.load():
            try:
                self.items[row["node_id"]] = EventItem(**row)
            except TypeError:
                continue

    def save(self) -> None:
        self.store.save(asdict(v) for v in self.items.values())

    def tick(self, now_ts: Optional[int] = None) -> None:
        now_ts = now_ts or _now()
        for it in self.items.values():
            it.decay_to(now_ts)
        self.save()
        # 归档不在每次 tick 跑：只在 3 / 7 / 15 天这三个"体检日"跑（每天最多一次）
        self.archive_stale(now_ts=now_ts)

    def archive_stale(self, days: int = EVENT_PRUNE_DAYS,
                      min_retention: float = EVENT_PRUNE_RETENTION,
                      now_ts: Optional[int] = None) -> int:
        """按"体检日"归档：3 天 / 7 天 / 15 天各查一次，不是每天都查。

    判据（已固结、且本身价值低：degraded 无 summary，或 imp≤0.2 且 a<0.15）：
    · 3 天体检：R < 0.35 → 归档（短期不活跃的清理）
    · 7 天体检：R < 0.30 → 归档（放宽一档）
    · ≥15 天 ：硬淘汰（终局关卡，之后任意一天都可能被清）
    只在这三个时点上判：一条记忆若在 3/7 天时还"想起来过"（raises S），
    就会活到 15 天那关；15 天还没死的，说明它真被反复复习过，长期保留。
    每天最多扫一次，避免 tick 频繁搬运文件。

"""
        now_ts = int(now_ts or _now())
        if now_ts - int(self._last_sweep or 0) < 86400:
            return 0
        self._last_sweep = now_ts
        stale: List[EventItem] = []
        for ev in self.items.values():
            if ev.status != "committed":
                continue
            dead_text = bool(ev.degraded) and not (ev.summary or "").strip()
            dead_weight = float(ev.imp or 0) <= 0.2 and float(ev.a or 0) < 0.15
            if not (dead_text or dead_weight):
                continue
            age_days = (now_ts - int(ev.ts or 0)) / 86400.0
            r = ev.retention(now_ts)
            if age_days >= EVENT_PRUNE_DAYS:
                stale.append(ev)                      # 15 天硬淘汰
            elif 7.0 <= age_days < 7.0 + 1.0:
                if r < min_retention * 0.86:           # 7 天体检
                    stale.append(ev)
            elif 3.0 <= age_days < 3.0 + 1.0:
                if r < min_retention:                  # 3 天体检
                    stale.append(ev)
        if not stale:
            return 0
        rows = self.archive.load()
        rows.extend(asdict(v) for v in stale)
        self.archive.save(rows)
        for ev in stale:
            self.items.pop(ev.node_id, None)
        self.save()
        return len(stale)

    def freeze_peak(
        self,
        *,
        ts: int,
        de_dt: float,
        peak_u: float,
        e_t: float,
        doc_id: Optional[str] = None,
        owner: str = "owner",
    ) -> str:
        """阶段一：同步冻结峰值。不调 LLM，不等待任何异步结果。

    owner：这轮对话的归属层（owner=鑫鑫 / qq:<号> / group:<群>）。
    冻结时就写死；注入时按会话取并集，避免把别人的事讲给鑫鑫听。

"""
        node_id = f"event:{int(ts * 1000)}"
        old = self.items.get(node_id)
        if old is None:
            old = EventItem(
                node_id=node_id,
                status="pending",
                frozen_at=int(ts),
                ts=int(ts),
                content="",
                a=float(e_t),
                de_dt=float(de_dt),
                peak_u=float(peak_u),
                doc_id=doc_id,
                owner=str(owner or "owner"),
                perspective=("self" if str(owner or "owner") == "owner" else "other"),
                last_update_ts=int(ts),
            )
            self.items[node_id] = old
        else:
            old.de_dt = float(de_dt)
            old.peak_u = max(old.peak_u, float(peak_u))
            old.a = max(old.a, float(e_t))
            if doc_id and not old.doc_id:
                old.doc_id = doc_id
            if not str(getattr(old, "owner", "") or ""):
                old.owner = str(owner or "owner")
        self.save()
        return node_id

    def commit(
        self,
        node_id: str,
        *,
        content: str,
        edge_kw: Optional[List[str]] = None,
        edge_emotion: Optional[List[str]] = None,
        emotion_tag: Optional[str] = None,
        imp: Optional[float] = None,
        degraded: bool = False,
    ) -> bool:
        """阶段二：异步摘要/实体/边/重要度写回；不改变已冻结的 de_dt/peak_u。
"""
        ev = self.items.get(node_id)
        if ev is None or ev.status != "pending":
            return False
        ev.content = str(content or "")[:EVENT_STORE_MAX]
        ev.edge_kw = list(edge_kw or [])
        ev.edge_emotion = list(edge_emotion or [])
        ev.emotion_tag = emotion_tag
        if imp is not None:
            ev.imp = round(min(1.0, max(0.0, float(imp))), 1)
        ev.degraded = bool(degraded)
        ev.status = "committed"
        self.save()
        return True

    def boost(self, node_id: str, delta: float = 0.12, now_ts: Optional[int] = None,
              save: bool = True) -> None:
        now_ts = now_ts or _now()
        ev = self.items.get(node_id)
        if ev is None:
            return
        ev.a = min(1.0, ev.a + delta)
        ev.last_update_ts = now_ts
        if save:
            self.save()

    def invalidate_by_text(self, text: str, owner: str = "owner",
                            reason: str = "") -> List[str]:
        """纠错回写：用户说"不对/记错了"时，找到匹配的事件打标。

    返回被打标的 node_id 列表。打标后激活 a 永久降权到 5%。

"""
        if not text or len(text) < 2:
            return []
        q = grams(text)
        now_ts = _now()
        hit_ids = []
        for ev in self.items.values():
            if ev.invalidated or ev.status != "committed":
                continue
            if str(ev.owner) != str(owner):
                continue
            text2 = f"{ev.content} {' '.join(ev.edge_kw)}"
            overlap = len(q & grams(text2))
            if overlap >= 2:
                ev.invalidated = True
                ev.invalidated_reason = reason or text[:50]
                ev.invalidated_ts = now_ts
                ev.a = 0.05  # 永久降权，但不删除
                hit_ids.append(ev.node_id)
        if hit_ids:
            self.save()
        return hit_ids

    def retrieve(self, query: str, top_n: int = EVENT_TOP_N,
                 min_score: float = 0.0,
                 use_dynamics: bool = True,
                 owners: Optional[List[str]] = None,
                 admit: Optional[Any] = None) -> List[EventItem]:
        """事件优先；只取 committed，pending 不拿去做表达。
    min_score：召回门槛（久远且无相关的旧事件不进提示词，省 Token）。
    imp 以乘性参与排序（与相关度耦合，不再是常数奖励）。
    use_dynamics=False 时退化为纯字面重合排序（消融 B/C 组对照）。
    admit：相关性准入谓词，先于 top_n 切片过滤；None = 不设闸。

"""
        q = grams(query)

        def score(ev: EventItem) -> float:
            text = f"{ev.content} {' '.join(ev.edge_kw)}"
            overlap = len(q & grams(text)) if q else 0
            if not use_dynamics:
                # 消融对照：不含激活 a、不含 imp 调制，只留字面重合。
                return overlap * 2.0
            # 纠错回写：invalidated 的事件永久降权到 5%
            inv_penalty = 0.05 if ev.invalidated else 1.0
            # 乘性微调（0.8+0.2·imp），语义同 FactBank.retrieve：未评分不重罚。
            # a 系数 0.35：a 是 freeze_peak 冻结的峰值、只降不升，旧事件能长期
            # 靠 a=1.0 拿到 ~0.4 的底分，任何 query 都挤进 top_n。压低后
            # 字面重合（overlap·2.0）重新主导，"日子"靠 timeline 单独兜。
            base = overlap * 2.0 + ev.a * EVENT_A_WEIGHT + 0.10
            return base * (0.8 + 0.2 * min(1.0, max(0.0, ev.imp))) * inv_penalty

        pool = [e for e in self.items.values() if e.status == "committed"]
        if owners:
            allow = set(str(o) for o in owners)
            pool = [e for e in pool if str(e.owner) in allow]
        # 相关性准入闸：先过内容重合这一关，再参与排序和 top_n 切片。
        if admit is not None:
            pool = [e for e in pool if admit(e)]
        rows = sorted(pool, key=score, reverse=True)[: max(1, top_n)]
        out = [ev for ev in rows if score(ev) >= float(min_score)]
        # 复习效应（同 FactBank：实体重合 ≥2 且跨过 24h 时间阀才算一次复习）
        now_ts = _now()
        for ev in out:
            text = f"{ev.content} {' '.join(ev.edge_kw)}"
            overlap = len(q & grams(text)) if q else 0
            if overlap < RECALL_MIN_OVERLAP:
                continue
            if now_ts - int(ev.last_recall_ts or 0) < RECALL_MIN_GAP:
                continue
            ev.recalls = min(STAB_RECALL_MAX, int(ev.recalls or 0) + 1)
            ev.last_recall_ts = now_ts
            ev.last_update_ts = now_ts
        return out

    def timeline(self, days: int = TIMELINE_DAYS, per_day: int = 1,
                 now_ts: Optional[int] = None,
                 owners: Optional[List[str]] = None) -> List[EventItem]:
        """时间线兜底：最近 days 天，每天最多 per_day 条可注入事件。

    与 query 无关——补的是"日子"这一维，避免 event_top_n 被 a 高的
    老事件长期独占。同一天内按 imp → a → ts 依次取最高。

"""
        now_ts = int(now_ts or _now())
        today = datetime.fromtimestamp(now_ts).date()
        by_day: Dict[int, List[EventItem]] = {}
        for ev in self.items.values():
            if ev.status != "committed":
                continue
            if owners and str(ev.owner) not in set(str(o) for o in owners):
                continue
            text = (ev.summary or "").strip()
            if not text:
                # 与注入侧同口径：只拦真原文（多行/说话人前缀）。超长的单行
                # 固结摘要按下面的 limit 裁后可进时间线，否则这批事件在
                # "这些天的片段"里同样消失（存量 105 条）。
                if not ev.content or is_raw_transcript(ev.content):
                    continue
                text = (ev.content or "").strip()
            d = datetime.fromtimestamp(ev.ts).date()
            delta = (today - d).days
            if delta < 0 or delta >= days:
                continue
            by_day.setdefault(delta, []).append(ev)
        out: List[EventItem] = []
        for delta in sorted(by_day):
            rows = sorted(by_day[delta],
                          # 同一天内先按 imp（取到一位小数，别让 0.85/0.9 的浮点
                          # 差把当天主线挤掉），再按 ts **升序**——一天里最早的
                          # 那条通常是主线（"早上八点考试"），取最新容易抽到收尾碎话。
                          key=lambda e: (-round(float(e.imp or 0), 1), int(e.ts or 0)))
            out.extend(rows[: max(1, per_day)])
        return out


# 顶层：与心智 ODE 对接的接口
class MemoryV2:
    """心智侧唯一入口。所有方法都不应阻塞主对话循环。
"""

    def __init__(self, base_dir: str | Path):
        base = Path(base_dir)
        base.mkdir(parents=True, exist_ok=True)
        self.facts = FactBank(base / "fact.json")
        self.events = EventBank(base / "event_snapshot.json")

    # （旧 MemoryV2.tick(delta_hours) 已删除：它是唯一不带 imp 调制的衰减入口，
    # 留着就是"谁调谁绕过 λ_eff"；统一走 FactBank/EventBank.tick(now_ts)。）

    # ---- 阶段一：ODE 事件检测直接调用，同步冻结 ----
    def on_ode_peak(
        self,
        *,
        de_dt: float,
        peak_u: float,
        e_t: float,
        ts: Optional[int] = None,
        doc_id: Optional[str] = None,
        force: bool = False,
        owner: str = "owner",
    ) -> Optional[str]:
        """满足 |de/dt| 或 u 峰值时冻结；返回 pending node_id。
"""
        if not force and abs(de_dt) < EPS_DE_DT and peak_u < U_PEAK_THRESH:
            return None
        ts = int(ts or _now())
        node_id = self.events.freeze_peak(
            ts=ts, de_dt=de_dt, peak_u=peak_u, e_t=e_t, doc_id=doc_id,
            owner=owner,
        )
        # 调用方在这里同步做：graph.add_pending_event(node_id, ...)
        # 以及情绪场强迫项 mind.add_memory_forcing(event_items)
        return node_id

    # ---- 阶段二：异步任务，不阻塞峰值 ----
    def commit_pending(
        self,
        node_id: str,
        *,
        content: str,
        edge_kw: Optional[List[str]] = None,
        edge_emotion: Optional[List[str]] = None,
        emotion_tag: Optional[str] = None,
        imp: Optional[float] = None,
        degraded: bool = False,
    ) -> bool:
        return self.events.commit(
            node_id,
            content=content,
            edge_kw=edge_kw,
            edge_emotion=edge_emotion,
            emotion_tag=emotion_tag,
            imp=imp,
            degraded=degraded,
        )

    # ---- 检索：先更新激活，再由行为层决定是否拼 prompt ----
    def recall(self, query: str, fact_top_n: int = FACT_TOP_N,
               event_top_n: int = EVENT_TOP_N,
               use_dynamics: bool = True,
               owners: Optional[List[str]] = None,
               admit_fact: Optional[Any] = None,
               admit_event: Optional[Any] = None
               ) -> Tuple[List[FactItem], List[EventItem]]:
        """owners：本会话可见的归属层（全局 owner + 当前个人/群层）。
    传 None = 不过滤（自检脚本、老调用路径照旧全库）。
    admit_fact / admit_event： 相关性准入谓词，None = 不设闸。

"""
        facts = self.facts.retrieve(
            query, fact_top_n, MIN_FACT_SCORE, use_dynamics=use_dynamics,
            owners=owners, admit=admit_fact)
        events = self.events.retrieve(
            query, event_top_n, MIN_EVENT_SCORE, use_dynamics=use_dynamics,
            owners=owners, admit=admit_event)
        # 批量 boost 后各落盘一次（注入钩子里逐条 save 会放大同步 IO）
        for it in facts:
            self.facts.boost(it.fact_id, 0.04, save=False)
        for ev in events:
            self.events.boost(ev.node_id, 0.08, save=False)
        if facts:
            self.facts.save()
        if events:
            self.events.save()
        return facts, events

    def prompt_block(self, facts: List[FactItem], events: List[EventItem]) -> str:
        """只在行为层决定开口后调用；未调用则这些记忆不占 prompt token。

    非 owner 层的行带 [QQ…] 前缀，说明"这是别人说的"，不是鑫鑫的经历。

"""
        lines: List[str] = []
        for it in facts:
            lines.append("%s- %s%s：%s" % (
                _persp_prefix(it),
                it.subject, it.predicate, it.obj))
        for ev in events:
            if ev.content:
                lines.append("%s- %s" % (
                    _persp_prefix(ev),
                    ev.content[:EVENT_CONTENT_MAX]))
        return "\n".join(lines)

    # ---- 冲突写入：供 EgoRegulator / GuardAuditor 调用 ----
    def add_fact(
        self,
        *,
        subject: str,
        predicate: str,
        obj: str,
        weight: float = 0.5,
        conflict_group: Optional[str] = None,
        invariant_bind: Optional[List[str]] = None,
        source_doc_id: Optional[str] = None,
        is_core: bool = False,
        imp: Optional[float] = None,
        save: bool = True,
        owner: str = "owner",
        involved: Optional[List[str]] = None,
        scope: str = "",
    ) -> Tuple[str, bool]:
        owner = str(owner or "owner").strip() or "owner"
        # involved 是"产生这条记忆时的对话对象"，落库即写、零成本、零 LLM。
        # 没显式给就按 owner 推：owner 层=鑫鑫自己（可见），个人/群层=该对象。
        if involved is None:
            involved = [] if owner == "owner" else [owner]
        involved = [str(x) for x in involved if str(x or "").strip()]
        scope = str(scope or "").strip()
        if scope not in ("private", "shared", "public"):
            # 有对话对象 → 对这段对话可见；没有 → 默认不对外（推不出的不分享）
            scope = "shared" if (involved or owner == "owner") else "private"
        # 冲突簇键是 _apply_conflict 唯一缺的赋值方：此前只有消费端、没有生产端，
        # 整段博弈逻辑一直是死代码。单值谓词在这里自动成簇，多值谓词不聚类。
        if conflict_group is None:
            conflict_group = cluster_key(subject, predicate, owner)
        # 归属进哈希：owner 层沿用旧公式（与存量 461 条继续合并），
        # 个人/群层加前缀 —— 同一句话由不同人说出=两条，不会被互相读完。
        seed = f"{subject}|{predicate}|{obj}"
        if owner != "owner":
            seed = f"{owner}|{seed}"
        fact_id = "fact:" + hashlib.sha1(seed.encode("utf-8")).hexdigest()[:16]
        item = FactItem(
            fact_id=fact_id,
            subject=str(subject),
            predicate=str(predicate),
            obj=str(obj),
            owner=owner,
            perspective=("self" if owner == "owner" else "other"),
            weight=float(weight),
            decay_factor=0.998 if is_core else 0.992,
            last_update_ts=_now(),
            conflict_group=conflict_group,
            invariant_bind=list(invariant_bind or []),
            source_doc_id=source_doc_id,
            is_core=bool(is_core),
            imp=round(min(1.0, max(0.0, float(imp))), 1) if imp is not None else 0.0,
            involved=involved,
            scope=scope,
        )
        fid, added = self.facts.add(item, save=save)
        if not added and imp is not None:
            # 合并命中旧事实：重要度只升不降（"下周面试"0.9 不被闲聊重记降为 0.2）
            old = self.facts.items.get(fid)
            if old is not None:
                old.imp = round(max(float(old.imp), min(1.0, max(0.0, float(imp)))), 1)
        return fid, added


# 自检 / 存量回填（不依赖 AstrBot，可在命令行直接跑）
def _backfill_imp(root: Path, force: bool = False) -> None:
    """存量 imp 回填：规则三档 0.9/0.4/0.2（与 memory.py 规则兜底同口径）。

    强事 0.9（约定/生病/考试/身份…）、计划 0.4（明天/约好/记得…）、其余 0.2。
    幂等：已有评分（imp>0，含 LLM 自评）的条目跳过，--force 才覆盖。
    跑完打印分布（目标均值 ~0.4、≥0.8 占比 <15%）。

"""
    strong = re.compile(
        r"(约定|答应|承诺|生日|生病|吃药|考试|面试|还钱|借钱|身份证|全名|我叫)")
    plan = re.compile(r"(明天|今晚|晚上|周末|下周|约好|记得|别忘了|一起|准备|要去)")
    mem = MemoryV2(root)
    vals: list[float] = []
    skipped = 0
    for it in mem.facts.items.values():
        if not force and float(it.imp or 0) > 0:
            skipped += 1
            continue
        t = f"{it.subject}{it.predicate}{it.obj}"
        it.imp = 0.9 if strong.search(t) else (0.4 if plan.search(t) else 0.2)
        vals.append(it.imp)
    for ev in mem.events.items.values():
        if not force and float(ev.imp or 0) > 0:
            skipped += 1
            continue
        t = f"{ev.content} {' '.join(ev.edge_kw)}"
        ev.imp = 0.9 if strong.search(t) else (0.4 if plan.search(t) else 0.2)
        vals.append(ev.imp)
    mem.facts.save()
    mem.events.save()
    n = len(vals)
    hi = sum(1 for v in vals if v >= 0.8)
    print(f"backfilled {n} items, skipped {skipped} already-scored"
          f" (fact {len(mem.facts.items)} / event {len(mem.events.items)})")
    if n:
        print(f"imp mean={sum(vals) / n:.3f}  >=0.8: {hi} ({100.0 * hi / n:.1f}%)")
        for v in (0.9, 0.4, 0.2):
            print(f"  {v}: {sum(1 for x in vals if abs(x - v) < 1e-6)}")


def _degrade_legacy(root: Path) -> None:
    """存量原文兜底事件打 degraded：按 is_degraded_content 统一口径重算（可升可降）。

    event_snapshot.json；这些行经"近 12h 豁免"漏进每轮 prompt。

    注意（写盘竞态）：本函数会整库 save。若 AstrBot 正在运行，它的
    100s~300s tick 也会 save 同一个 JSON，后写者覆盖先写者——曾出现
    "CLI 标记 380 条、运行实例 tick 落盘后变回 0"。
    跑完再启动。

"""
    mem = MemoryV2(root)
    n = 0
    un = 0
    for ev in mem.events.items.values():
        c = ev.content or ""
        want = is_degraded_content(c)
        if want and not bool(ev.degraded):
            ev.degraded = True
            n += 1
        elif not want and bool(ev.degraded):
            # 旧口径（>80 字）误伤的合格摘要（85~100 字、单行）重新放回注入
            ev.degraded = False
            un += 1
    mem.events.save()
    print(f"marked {n} degraded, unmarked {un} of {len(mem.events.items)} events")


def _psi_snapshot() -> dict:
    """读 ψ 快照（30 秒节流）；文件缺失/损坏就沿用上次值。
"""
    now = time.time()
    if now - float(_PSI_CACHE["ts"] or 0.0) < 30.0 and _PSI_CACHE["psi"]:
        return _PSI_CACHE["psi"]
    try:
        data = json.loads(_PSI_PATH.read_text(encoding="utf-8-sig"))
        psi = data.get("psi") or {}
        _PSI_CACHE["psi"] = psi if isinstance(psi, dict) else {}
    except Exception:  # noqa: BLE001 - 读不到不影响注入
        pass
    _PSI_CACHE["ts"] = now
    return _PSI_CACHE["psi"]
from .transcript_store import TranscriptStore
from .relational import (RelationStore, quota, valence_from_text,
                         visible_weight)
from .selfstate import SessionStore, session_block, scene_recall_block
from .modes import mode_for, hint as mode_hint_of, MODE_COMPANION, MODE_RESTRICTED
from .commitments import CommitmentLedger, extract as extract_commit
from .roster import Roster

# 数据目录沿用旧契约（与 tools/memory_maint.py 的自检路径一致）
NAME = "astrbot_plugin_qq_toolbox"
# 单条事实注入的字数上限：存量 v1 事实会有 80~110 字的长句，一条吃光预算
FACT_LINE_MAX = 60

# 称呼口径：对方叫「鑫鑫」，她自己叫「小满」。记忆与转写里不使用「主人」「宠物」这类称呼。
OWNER_NAME = "鑫鑫"

# ---- 记忆披露梯度（Disclosure Ladder）----
# 观众分三档，同一批记忆按档位改写，而不是"给 / 不给"的二值开关：
# D3 本人：原样。他要的是完整记忆，任何改写都是丢信息。
# D2 熟人：去号码、去日期、专名换成「他」，保留事件轮廓。认得出来"有这么件事"，
# 但认不出"是谁的事"，也不足以反查到人。
# D1 陌生/群聊：在 D2 基础上只留关系骨架，纯事实型条目（成绩、职务、金额、
# 目标院校）整条丢弃。她仍能说"有个人对我好"，但说不出是谁、发生过什么。
# 人格设定，不在记忆层），反而把"共同经历"一起丢了。分层改写才是正确的粒度。
OWNER_ALIASES = ("冰裂纹的熵", "（本人）", "俊鑫", OWNER_NAME)

# D1 保留词：关系与情绪，是"她有自己的生活"这一点的骨架
_RELATION_HINTS = (
    "爱", "在乎", "关心", "喜欢", "陪我", "陪她", "约定", "名字", "生气",
    "担心", "想", "重要", "对我好", "抱", "哭", "笑", "哄", "等",
)
# D1 丢弃词：纯事实，一旦泄漏等于身份或隐私暴露
_PURE_FACT_HINTS = (
    "绩点", "排名", "组长", "奖学金", "竞赛", "一等奖", "二等奖", "三等奖",
    "入党", "目标", "院校", "元", "余额", "密码", "身份证", "手机号",
    "课表", "宿舍", "专业", "学分", "考试", "简历", "实习", "offer",
)

# 归属可见性（v5）：非鑫鑫会话要不要读 owner 层（鑫鑫的私有记忆）。
# True = 老行为：一个库全共享，靠"注入归属声明 + 输出号码护栏"兜底，
# 好处是 D 组在新号上也有记忆可答，Day -1 的锚点直接生效。
# False = 严格隔离：外人只看自己那一层（更干净，但新号开局空白，
OWNER_LAYER_VISIBLE_TO_OTHERS = True
SELF_NAME = "小满"

# 时间线三档：(天数上界, 系数, 单条字数上限, 档名)。三档互不重叠——
# 越近的档系数越高、字数越宽、给的名额越多；越远的档越压缩，因为"最近的
# 那几天"才是她会主动提起的。天数上界之差构成各档的区间：0~2 / 3~6 / 7~14 天。
TIMELINE_TIERS = (
    (3, 1.00, 36, "近三天"),
    (7, 0.85, 30, "近一周"),
    (15, 0.70, 24, "近半月"),
)
# 兜底单条上限（命中不了任何档时用）
TIMELINE_LINE_MAX = TIMELINE_TIERS[0][2]

_COMMIT_PROMPT = """你是记忆整理助手。下面是「助手」和「用户」刚刚的一段对话记录。
称呼里不要出现「主人」「宠物」「饲主」这类说法，转写里也别用。
请输出 JSON：
{"event": "用不超过100字概括这段对话里发生的事，写清楚时间点和结果",
 "emotion_tag": "happy/sad/angry/fear/love/surprise/calm 里选一个最贴近的",
 "imp": 0.0到1.0（一位小数，凭你自己的感觉：这件事在你心里有多重）,
 "facts": [{"p": "谓词短语（≤10字，如：喜欢吃/养的猫叫/约好/在准备/讨厌）",
            "o": "宾语短语（≤24字）", "imp": 0.0到1.0（一位小数）}]}
facts 最多 3 条，只记稳定的事（身份、喜好、约定、近况），没有就给 []。
imp 判定口径（防止什么都重要）：≥0.85 万一忘了会真的出事（约定/考试/生病/生日/身份）；
0.6-0.8 值得主动想起来（明确计划、情绪事件、他反复提过的偏好）；0.4-0.5 日常交流；
≤0.3 闲聊寒暄。只输出 JSON，不要解释。"""

# 重要度规则兜底：仅在 LLM 未给出 imp（超时/解析失败）时使用，不做 max
_RULE_IMP_STRONG_RX = re.compile(
    r"(约定|答应|承诺|生日|生病|吃药|考试|面试|还钱|借钱|身份证|全名|我叫)")
_RULE_IMP_PLAN_RX = re.compile(
    r"(明天|今晚|晚上|周末|下周|约好|记得|别忘了|一起|准备|要去)")

_MEM_PROMISE_RX = re.compile(r"(约好|答应|说好|承诺|约定|生日|下次|等你|回来)")

HELP_TEXT = """记忆相关指令：
/记忆  看看我记得关于你的事
/记住 <内容>  手动记一件事（核心记忆，不衰减）
/忘掉 <关键词>  删掉相关的一条事实
/清空记忆  清空自己的事实层（鑫鑫可加「全部」）
/记忆帮助  显示这段说明"""


class MemoryMixin(SuiteBase):
    # ==================== 初始化 ====================

    def setup_memory(self) -> None:
        # 数据在 plugin_data/<NAME>/memory_v2/ 下（fact.json / event_snapshot.json）
        base = Path(self.module_data_dir(NAME)) / "memory_v2"
        self._mem_base = Path(base)
        self._memv2 = MemoryV2(base)
        # 逐字归档库（方案 A）：本地 SQLite，与 JSON 摘要层并行
        self._transcript = TranscriptStore(Path(base) / "transcript.db")
        # z_r(o) 关系层 / z_s(s) 会话实例层
        self._rel = RelationStore(Path(base) / "relation_state.json")
        self._sess = SessionStore(Path(base) / "session_state.json")
        # 双姿态路由（生活助理 / 情感陪伴）与承诺账簿：都按会话 tag 分片
        self._known_ids: set[str] = set()
        self._commit = CommitmentLedger(Path(base) / "commitments.json")
        # 熟人名单：她只能"提议"，改名单只能由鑫鑫一句话触发（见 roster.py 头注）
        self._roster = Roster(Path(base))
        try:  # 她自己的号 + 鑫鑫号永不成候选（否则她会提议把"她自己"记成熟人）
            self._roster.set_exclude([
                getattr(self, "bot_qid", ""), getattr(self, "owner_qid", ""),
                *self._roster.known()])
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"[identity] 名单排除初始化失败: {type(exc).__name__} {exc}")
        # M1/M2 采集：每次注入的 w / R_o / 逐条 owner 落 jsonl
        self._mem_trace_path = Path(base) / "metrics_trace.jsonl"
        self._mem_commit_cache: dict[str, tuple[float, bool]] = {}
        # 滚动缓冲：最近的对话原文快照（峰值冻结时取材；重启丢失，不落盘）
        self._mem_buffer: list[dict[str, Any]] = []
        self._mem_last_content_ts: float = 0.0
        # 峰值检测状态
        self._mem_prev_e: dict[str, float] | None = None
        self._mem_prev_ts: float = 0.0
        self._mem_last_freeze: float = 0.0
        # 错峰积压：忙时段（08–22）判定该固结但不花钱，只把节点 id 排到这里，
        # 到闲时（22–08）逐个补跑。字段：(node_id, owner, 判定时刻)。
        # 上限 12 条、超 12 小时作废——防止某天白天大爆发攒出几十条，
        # 22 点整点一次性打出去反而把请求数堆起来。
        self._mem_pending_nodes: list[tuple[str, str, float]] = []
        self._mem_last_bank_tick: float = 0.0
        # imp 滚动分布：窗口级通胀抑制 + 分布日志用；落盘 imp_hist.json 跨重启保留
        self._mem_imp_hist_path = Path(base) / "imp_hist.json"
        try:
            self._mem_imp_hist: list[float] = [
                float(v) for v in json.loads(
                    self._mem_imp_hist_path.read_text(encoding="utf-8"))
                if isinstance(v, (int, float))
            ][-100:]
        except Exception:  # noqa: BLE001 - 缺文件/坏 JSON 时从空开始
            self._mem_imp_hist = []
        self._mem_tasks: set[asyncio.Task] = set()
        # 固结解析失败计数 / provider 配置告警一次性标记
        self._mem_parse_fails = 0
        self._mem_provider_warned = False
        self._mem_provider_logged = False

    @filter.on_astrbot_loaded()
    async def _mem_on_loaded(self):
        """AstrBot 加载完成后打印记忆统计——setup_memory 执行早于日志 handler
    就绪，放这里才不会把「记忆链路就绪」吞掉。

"""
        n_facts = len(self._memv2.facts.items)
        n_events = sum(
            1 for e in self._memv2.events.items.values() if e.status == "committed"
        )
        logger.info("[memoryv2] 记忆链路就绪：事实 %d 条 / 情景事件 %d 条", n_facts, n_events)
        # 错峰守护：白天排队的固结需要有人在 22 点后把它们跑掉，不能指望用户加班。
        self._mem_start_quiet_worker()
        # 关系层冷启动分档：事实库里出现过的 owner 视为熟人（R=0.70），避免把
        # "第一次出现但其实是熟人"按 0.15 误伤成陌生人（共享层名额只剩 2 条）。
        # 同时给存量事实补冲突簇键（只写标签，不动权重、不触发博弈）。
        try:
            known = {
                str(getattr(it, "owner", "owner"))
                for it in self._memv2.facts.items.values()
                if str(getattr(it, "owner", "owner")).startswith(("qq:", "group:"))
            }
            seeded = self._rel.register_known(known)
            pinned = self._rel.pin_owner()
            if pinned:
                self._rel.save()
            added = self._memv2.facts.backfill_conflict_groups()
            if added:
                self._memv2.facts.save()
            logger.info("[memoryv2] 熟人种子 %d 个（已知 %d），冲突簇键补 %d 条，owner R 钉值=%s",
                        seeded, len(known), added, pinned)
            # 熟人名单（权限层的第二档）：来源是"事实库里出现过的人"+"关系层已抬过 R 的人"
            # +配置里的手写名单。判定是离散的（在不在这个集合里），不是打分。
            ids: set[str] = set()
            for tag in known:
                if tag.startswith("qq:"):
                    ids.add(tag[3:])
            try:
                for obj in (self._rel.__dict__.get("rows") or {}):
                    s = str(obj)
                    if s.startswith("qq:"):
                        ids.add(s[3:])
            except Exception:  # noqa: BLE001
                pass
            try:
                raw = str(self._memory_cfg("known_friends", "") or "")
                for x in re.split(r"[,，;；\s]+", raw):
                    x = x.strip()
                    if x:
                        ids.add(x[3:] if x.startswith("qq:") else x)
            except Exception:  # noqa: BLE001
                pass
            # 独立文件优先：AstrBot 启动时会按插件 schema 重写配置文件，

            # 所以名单放在数据目录，不进配置 schema。
            try:
                kf = self._mem_base / "known_friends.json"
                if kf.exists():
                    raw_kf = json.loads(kf.read_text(encoding="utf-8-sig"))
                    seq = raw_kf if isinstance(raw_kf, list) else (
                        raw_kf.get("friends") if isinstance(raw_kf, dict) else [])
                    for x in seq or []:
                        s = str(x).strip()
                        if s:
                            ids.add(s[3:] if s.startswith("qq:") else s)
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"[identity] 熟人名单文件读取失败: {type(exc).__name__} {exc}")
            self._known_ids = ids
            logger.info("[identity] 熟人名单 %d 个：%s", len(ids),
                        ",".join(sorted(ids)[:6]) or "-")
        except Exception as exc:  # noqa: BLE001 - 初始化失败不阻断启动
            logger.warning(f"[memoryv2] 关系层/冲突簇初始化失败: {type(exc).__name__} {exc}")
        # 启动时就把"固结打分模型到底能不能解析到"说清楚：配了 id 但 inst_map 里
        # 没有时会静默回落会话默认模型，光看日志里的 imp 是看不出来的。
        try:
            pid = str(self._memory_cfg("extract_provider_id") or "").strip()
            pm = getattr(self.context, "provider_manager", None)
            inst = getattr(pm, "inst_map", None)
            keys = sorted(inst.keys()) if isinstance(inst, dict) else []
            if pid:
                hit = pid in keys
                logger.info("[memoryv2] 固结打分模型 %s：%s（现有 provider: %s）",
                            pid, "已注册" if hit else "未注册→会回落会话默认",
                            ", ".join(keys) or "无")
            else:
                logger.info("[memoryv2] 固结打分模型：未配置（回落会话默认，imp 可能全是一个值）")
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"[memoryv2] 固结模型自检失败: {exc}")
        # 实验组自检：切组后必须能在启动日志里看到，否则会以为切了实际没切。
        # a_none 组不注入记忆、不打注入日志，没有这一行就完全无法确认生效。
        try:
            raw_exp = None
            cfg = getattr(self, "config", None)
            if isinstance(cfg, dict):
                raw_exp = cfg.get("experiment")
            elif cfg is not None:
                raw_exp = getattr(cfg, "get", lambda *_: None)("experiment")
            exp = raw_exp if isinstance(raw_exp, dict) else {}
            logger.info(
                "[memoryv2][exp] 生效组=%s（experiment.enabled=%s，timeline_on_demand=%s）",
                self._experiment_group(), bool(exp.get("enabled", False)),
                self._timeline_on_demand())
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"[memoryv2][exp] 组别自检失败: {exc}")

    def _memory_cfg(self, key: str, default: Any = None) -> Any:
        return self.cfg("memory", key, default)

    def _timeline_on_demand(self) -> bool:
        """放在 memory.basic 里，与 fact_top_n 同层，读取方式与它们一致。
"""
        try:
            return bool(self._memory_cfg("timeline_on_demand", False))
        except Exception:  # noqa: BLE001 - 读配置失败就退回旧行为
            return False

    # 准入闸豁免口径与 _mem_format_recall 的注入豁免保持一致：
    # 核心事实 / imp≥0.8 / 近 12h 事件，零重合也准入。
    _GATE_RECENT_SECONDS = 12 * 3600
    _GATE_SHORT_QUERY = 4

    def _mem_recall_admit(self, query: str, now_ts: int):
        """构造相关性准入谓词 (admit_fact, admit_event)。

    关掉 recall_gate、或消融纯字面组（use_dynamics=False）时调用方应传
    (None, None)，检索行为与改造前一致。谓词只决定"有没有资格进候选池"，
    不改分值、不改排序、不动衰减。被闸掉的条数记在 _mem_gate_dropped，
    供注入日志核对误杀。

"""
        try:
            gate_on = bool(self._memory_cfg("recall_gate", True))
            min_ratio = float(self._memory_cfg("recall_gate_min_ratio", 0.25))
            min_ratio = min(1.0, max(0.0, min_ratio))
        except (TypeError, ValueError):
            gate_on, min_ratio = True, 0.25
        if not gate_on:
            return None, None

        qc = content_grams(query)
        qlen = len(qc)
        dropped = {"fact": 0, "event": 0}

        def _admit(text: str, kind: str, exempt: bool) -> bool:
            if exempt or qlen == 0:
                return True
            ov = len(qc & content_grams(text))
            if ov == 0:
                dropped[kind] += 1
                return False
            if qlen <= self._GATE_SHORT_QUERY:
                return True
            ok = ov / qlen >= min_ratio
            if not ok:
                dropped[kind] += 1
            return ok

        def admit_fact(it) -> bool:
            exempt = (bool(getattr(it, "is_core", False))
                      or float(getattr(it, "imp") or 0) >= 0.8)
            return _admit(f"{it.subject}{it.predicate}{it.obj}", "fact", exempt)

        def admit_event(ev) -> bool:
            recent = now_ts - int(getattr(ev, "ts", 0) or 0) <= self._GATE_RECENT_SECONDS
            exempt = recent or float(getattr(ev, "imp") or 0) >= 0.8
            return _admit(f"{ev.content} {' '.join(ev.edge_kw or [])}", "event", exempt)

        self._mem_gate_dropped = dropped
        return admit_fact, admit_event

    # ==================== 消融实验分组 ====================

    # 四组递进设计，每组只比上一组多一个变量，便于写进：
    # a_none 无记忆 —— 不注入任何记忆，纯人格 + 会话上下文
    # b_recall 纯语义召回 —— 只注入相关事实/事件，排序按字面重合（等价普通 RAG）
    # c_recall_timeline 召回 + 时序 —— 再加"这些天的片段"，补回日期维度
    # d_full 完整识海 —— 排序再叠加激活 a / 重要度 imp / weight 动力学
    # e_partitioned 自我状态分区 —— d_full + z_p/z_r(o)/z_s(s) 三分解、
    # 共享层按 w_visible 连续门控、视角标记、时间线隔离
    # 默认 d_full：不配 experiment 时行为与改造前完全一致。
    EXPERIMENT_GROUPS = ("a_none", "b_recall", "c_recall_timeline", "d_full",
                         "e_partitioned")

    # 态默认：没有 experiment 配置（或未开启）时也跑自我状态分区。
    # 先把 6.9–6.11 的构想落成默认行为，不再依赖实验开关；要做消融时显式配
    # experiment.group 即可（a/b/c/d 四组保持原语义，仍然可用）。
    PRODUCTION_GROUP = "e_partitioned"

    def _experiment_group(self) -> str:
        """读实验组别；未开启实验或值非法时回落 PRODUCTION_GROUP。

    直接取 config["experiment"] 而不是走 self.cfg：cfg 在目标分组不存在时
    会全表递归找同名键，可能命中 memory.basic.enabled 之类，把"没配实验"
    误判成"实验已开启"。

"""
        try:
            exp: dict[str, Any] = {}
            config = getattr(self, "config", None)
            if isinstance(config, dict):
                raw_exp = config.get("experiment")
                exp = raw_exp if isinstance(raw_exp, dict) else {}
            elif config is not None:
                raw_exp = getattr(config, "get", lambda *_: None)("experiment")
                exp = raw_exp if isinstance(raw_exp, dict) else {}
            else:
                return self.PRODUCTION_GROUP
            if not bool(exp.get("enabled", False)):
                return self.PRODUCTION_GROUP
            raw = str(exp.get("group", "d_full") or "d_full").strip()
            if raw not in self.EXPERIMENT_GROUPS:
                logger.warning(
                    "[exp] 未知组别 %r，回落 %s（可选：%s）",
                    raw, self.PRODUCTION_GROUP, " / ".join(self.EXPERIMENT_GROUPS))
                return self.PRODUCTION_GROUP
            label = str(exp.get("label", "") or "").strip()
            # 只在组别变化时打一次，避免每轮注入都刷同一条
            if getattr(self, "_exp_logged", None) != raw:
                self._exp_logged = raw
                logger.info("[exp:%s] 实验分组=%s %s", raw, raw,
                            label or "未标注批次")
            return raw
        except Exception as exc:  # noqa: BLE001 - 配置读失败不能打断对话
            logger.warning(f"[exp] 读取实验分组失败，按 {self.PRODUCTION_GROUP} 运行: {exc}")
            return self.PRODUCTION_GROUP

    # ==================== 写链路：观察消息 ====================

    @filter.event_message_type(filter.EventMessageType.ALL)
    async def memory_observe(self, event: AstrMessageEvent):
        """把用户消息存进滚动缓冲，供情绪峰值冻结时取对话原文。
"""
        if not bool(self._memory_cfg("enabled", True)):
            return
        try:
            sender = str(event.get_sender_id() or "")
            if not sender or sender == str(self.bot_qid):
                return
            text = await self._memory_text(event)
            if not text or text.startswith("/"):
                return
            now = time.time()
            # 取消承诺拦截：命中"取消/不用提醒/别叫我"就直接撤，不调 LLM 长流程
            CANCEL_RX = re.compile(r"(取消|不用提醒|别提醒|别叫我|不用叫|删掉|取消提醒|别催我|不用催)")
            if CANCEL_RX.search(text):
                kw = CANCEL_RX.sub("", text).strip(" ，,。、！!？?~～")
                if len(kw) >= 2:
                    _origin_cancel = str(getattr(event, "unified_msg_origin", "") or "")
                    tag = self._mem_owner_tag(sender, _origin_cancel)
                    removed = self._commit.cancel_by_text(tag, kw)
                    if removed:
                        event.set_extra("_shihai_cancel_reply",
                                         "好，取消了：" + "、".join(removed[:2]))
            _nm = str(getattr(event, "sender_name", "") or
                      (event.get_sender_name() if hasattr(event, "get_sender_name") else "") or "")
            self._mem_buffer.append(
                {"ts": now, "sender": sender, "name": _nm, "text": text[:120],
                 "origin": str(getattr(event, "unified_msg_origin", "") or "")})
            # 本轮归属层：冻结事件时写进 EventItem，注入时按会话取并集
            self._mem_last_owner = self._mem_owner_tag(
                sender, str(getattr(event, "unified_msg_origin", "") or ""))
            # 群聊要区分"谁在这个群里说了什么"：同一个 group 层会把 A 的私事
            # 也给 B 看到，所以固结时还要另存一份到发言人自己的 qq 层。
            self._mem_last_sender = sender
            # 群名片：群里用"小南瓜"这种称呼记事实，而不是记成 group:900000001
            self._mem_last_sender_name = str(
                getattr(event, "sender_name", "") or
                (event.get_sender_name() if hasattr(event, "get_sender_name") else "") or "")
            # z_r(o) / z_s(s) 推进（每条入站消息一次；故障只记 debug，不打断对话）
            self._mem_touch(
                self._mem_last_owner,
                str(getattr(event, "unified_msg_origin", "") or ""), text,
                str(getattr(event, "sender_name", "") or
                    (event.get_sender_name() if hasattr(event, "get_sender_name") else "") or ""))
            if len(self._mem_buffer) > 80:
                del self._mem_buffer[: len(self._mem_buffer) - 80]
            self._mem_last_content_ts = now
            # 逐字归档（方案 A）：用户原文落 SQLite，turn_id 存 extra，
            # 供发送后钩子归档小满回复时关联同一轮
            origin = str(getattr(event, "unified_msg_origin", "") or "")
            turn_id = f"{origin}#{now:.3f}"
            try:
                event.set_extra("_shihai_turn_id", turn_id)
                msg_id = str(getattr(event.message_obj, "message_id", "") or "")
                group_id = getattr(event.message_obj, "group_id", None)
                await asyncio.to_thread(
                    self._transcript.append,
                    role="user", content=text, ts=now, origin=origin,
                    sender_id=sender,
                    sender_name=str(event.get_sender_name() or ""),
                    group_id=str(group_id) if group_id else None,
                    kind="text", msg_id=msg_id or None, turn_id=turn_id)
            except Exception as exc:  # noqa: BLE001 - 归档失败不能打断对话
                logger.warning(f"[memoryv2] 逐字归档用户消息失败: {exc}")
        except Exception as exc:  # noqa: BLE001 - 观察失败不能打断对话
            logger.warning(f"[memoryv2] 观察消息失败: {exc}")

    async def _record_audio_text(self, comp: Any) -> str:
        """Record 组件 -> 文字 + 声学情绪提示。

    QQ 语音的引用形态不固定：可能是本地 path、``file:///`` 绝对路径、
    ``base64://`` 原始字节，或者一个几分钟过期的 http url。
    除了转文字，还提取声学特征（语速/能量/停顿），推断情绪提示注入 prompt。

"""
        try:
            from .asr import analyze_acoustics, transcribe, transcribe_bytes
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"[memoryv2] ASR 模块不可用: {exc}")
            return ""

        # 辅助：把声学分析结果格式化成文本
        def _format_acoustics(result: dict) -> str:
            text = result.get("text", "").strip()
            hint = result.get("emotion_hint", "")
            if not text:
                return ""
            if hint and hint != "语气正常":
                return f"{text}（声学感受：{hint}）"
            return text

        # 1) 本地绝对路径
        path = str(getattr(comp, "path", "") or "").strip()
        if path and os.path.isfile(path):
            # 读文件做声学分析
            try:
                with open(path, "rb") as f:
                    raw = f.read()
                result = await asyncio.to_thread(analyze_acoustics, raw)
                return _format_acoustics(result)
            except Exception:
                return await asyncio.to_thread(transcribe, path)

        file_ref = str(getattr(comp, "file", "") or "").strip()
        # 2) base64:// 原始字节
        if file_ref.startswith("base64://"):
            try:
                import base64 as _b64
                raw = _b64.b64decode(file_ref[9:])
            except Exception:  # noqa: BLE001
                raw = b""
            if raw:
                result = await asyncio.to_thread(analyze_acoustics, raw, ".silk")
                return _format_acoustics(result)
        # 3) file:/// 包裹的绝对路径
        if file_ref.startswith("file:///"):
            local = file_ref[8:]
            if os.path.isfile(local):
                try:
                    with open(local, "rb") as f:
                        raw = f.read()
                    result = await asyncio.to_thread(analyze_acoustics, raw)
                    return _format_acoustics(result)
                except Exception:
                    return await asyncio.to_thread(transcribe, local)
        elif file_ref and os.path.isfile(file_ref):
            try:
                with open(file_ref, "rb") as f:
                    raw = f.read()
                result = await asyncio.to_thread(analyze_acoustics, raw)
                return _format_acoustics(result)
            except Exception:
                return await asyncio.to_thread(transcribe, file_ref)

        # 4) 兜底：临时 url
        url = str(getattr(comp, "url", "") or "").strip()
        if url.startswith("http"):
            try:
                import requests
                resp = await asyncio.to_thread(requests.get, url, timeout=8)
                if resp.status_code == 200 and resp.content:
                    result = await asyncio.to_thread(analyze_acoustics, resp.content, ".silk")
                    return _format_acoustics(result)
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"[memoryv2] 语音下载失败: {type(exc).__name__} {exc}")
        logger.info("[memoryv2] 这条语音拿不到可读的音频文件，跳过转写")
        return ""

    async def _memory_text(self, event: AstrMessageEvent) -> str:
        try:
            chain = getattr(event, "message_obj", None)
            chain = getattr(chain, "message", None) or []
            text = ""
            for comp in chain:
                if isinstance(comp, Plain):
                    text += comp.text or ""
                elif comp.__class__.__name__ == "Record":
                    # 语音消息：用本地 ASR 转文字
                    try:
                        voice_text = await self._record_audio_text(comp)
                        if voice_text:
                            tagged = f"[语音]{voice_text}"
                            text += (" " + tagged) if text else tagged
                    except Exception as exc:  # noqa: BLE001
                        logger.warning(f"[memoryv2] 语音转写失败: {exc}")
        except Exception:  # noqa: BLE001
            text = ""
        if not text:
            text = str(getattr(event, "message_str", "") or "")
        text = text.strip()

        # 纠错回写：检测"不对/记错了/不是这样的"等纠错关键词，
        # 自动把匹配的旧记忆打标 invalidated，永久降权。
        # 解决"屡教不改"：旧错误事实不再和新事实竞争。
        if text and len(text) >= 4:
            self._detect_and_invalidate(text, event)

        return text


    _INVALIDATE_HINTS = (
        "不对", "记错了", "不是这样的", "不是的", "搞错了",
        "你记错了", "我说的不是", "我没说过", "我不是这个意思",
    )

    def _detect_and_invalidate(self, text: str, event: AstrMessageEvent) -> None:
        """检测纠错关键词，自动打标旧记忆。

    同时记录最近一次纠错的时间戳，供关系层（Familiarity）
    自动降温用——用户纠错 = 对小满不满意，关系温度应该降一点。

"""
        if not any(h in text for h in self._INVALIDATE_HINTS):
            return
        try:
            owner = "owner"
            sender = str(event.get_sender_id() or "")
            if sender and sender != str(self.owner_qid):
                owner = f"qq:{sender}"
            # 从纠错句里提取关键内容（去掉纠错词本身）
            for h in self._INVALIDATE_HINTS:
                text = text.replace(h, "")
            text = text.strip()
            if len(text) < 2:
                return
            # 打标事实和事件
            fact_hits = self._memv2.facts.invalidate_by_text(text, owner=owner, reason=text[:50])
            event_hits = self._memv2.events.invalidate_by_text(text, owner=owner, reason=text[:50])
            if fact_hits or event_hits:
                logger.info(
                    f"[memoryv2] 纠错打标：事实 {len(fact_hits)} 条，事件 {len(event_hits)} 条"
                )
                # 记录最近一次纠错的时间戳，供关系层自动降温
                self._last_invalidation_ts = time.time()
                self._last_invalidation_sender = sender
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"[memoryv2] 纠错检测失败: {exc}")

    def _mem_recent_dialogue(self, window: float = 1800.0,
                             owner: str = "") -> str:
        """最近 window 秒的对话原文，按说话人标注。

    一段，再由调用方给整段贴一个 owner —— 输入跨层、标签只有一个，等于把
    subject 全鑫鑫，含"冰裂纹的熵说他是在私聊里看到视频的"这种第三人转述）。
    按层取，输入和标签才同粒度。

"""
        now = time.time()
        lines: list[str] = []
        total = 0
        for item in reversed(self._mem_buffer):
            if now - float(item["ts"]) > window:
                break
            sender = str(item["sender"])
            if owner and self._mem_owner_tag(
                    sender, str(item.get("origin") or "")) != owner:
                continue
            if sender == str(self.owner_qid):
                who = OWNER_NAME
            elif sender == str(self.bot_qid):
                who = SELF_NAME
            else:
                # 群里人多，光凭 QQ 号固结时分不清谁说的；有群名片就用群名片。
                who = str(item.get("name") or "").strip()[:8] or f"QQ{sender}"
            line = f"{who}：{item['text']}"
            lines.append(line)
            total += len(line)
            if total >= 600:
                break
        lines.reverse()
        return "\n".join(lines)

    @staticmethod
    def _mem_top_grams(text: str, n: int = 3) -> list[str]:
        if not text:
            return []
        counts: dict[str, int] = {}
        for g in grams(text):
            counts[g] = counts.get(g, 0) + 1
        return [g for g, _c in sorted(counts.items(), key=lambda kv: -kv[1])[:n]]

    # ==================== 写链路：峰值检测 + 固结（看门狗调用） ====================

    # ---------------- 错峰固结（忙时排队 / 闲时补跑） ----------------

    def _drain_pending_freeze(self, now: float) -> None:
        """闲时段补跑一条积压固结。一次只取一条，避免 22:00 整点突发打一串请求。

    为什么不复用白天的 raw 快照：白天排队时**不存原文**（省内存也省磁盘），
    补跑时重新取"最近对话"。代价是节点与原文的对应会松一点——但固结本来就
    是"把最近的对话写进记忆"，节点只是标记该写的时刻，松这一点不影响语义。

"""
        node_id, owner, ts = self._mem_pending_nodes.pop(0)
        age_h = (now - ts) / 3600.0
        if age_h > 12:
            logger.info("[memoryv2] 积压固结过期丢弃 %s（排队 %.1f 小时）", node_id, age_h)
            return
        raw = self._mem_recent_dialogue(owner=owner) or self._mem_recent_dialogue()
        if not raw:
            logger.info("[memoryv2] 补跑 %s 时无对话可取，丢弃", node_id)
            return
        task = asyncio.create_task(self._mem_commit(node_id, raw, owner))
        self._mem_tasks.add(task)
        task.add_done_callback(self._mem_tasks.discard)
        logger.info("[memoryv2] 闲时补跑固结 %s（排队 %.1f 小时，%s）",
                    node_id, age_h, _qh.describe(now))

    def _mem_start_quiet_worker(self) -> None:
        """兜底轮询：memory_watch 只在"有对话"时被调用，22 点后若没人说话，
    白天排队的固结就永远等不到补跑。这里每 5 分钟看一眼，闲时才动作。

"""
        task = getattr(self, "_mem_quiet_task", None)
        if task is not None and not task.done():
            return
        self._mem_quiet_task = asyncio.create_task(self._mem_quiet_loop())

    async def _mem_quiet_loop(self) -> None:
        while True:
            try:
                await asyncio.sleep(300)
                if _qh.is_quiet() and self._mem_pending_nodes:
                    self._drain_pending_freeze(time.time())
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - 补跑失败不能拖垮整个插件
                logger.warning("[memoryv2] 闲时补跑守护异常 %s: %s",
                               type(exc).__name__, exc)

    async def memory_watch(self, state: dict[str, Any]) -> None:
        """行为层看门狗每轮调用：衰减推进 + 情绪峰值检测 + 异步固结。
"""
        if not bool(self._memory_cfg("enabled", True)):
            return
        now = time.time()
        # 闲时先补一条积压（有对话时顺带消费，不必等 5 分钟轮询）
        if _qh.is_quiet(now) and self._mem_pending_nodes:
            self._drain_pending_freeze(now)
        # 衰减：bank 内部按每条目的 last_update_ts 精确计算，调用频率无关；
        # 每 ≥5 分钟推进一次落盘，减少磁盘写
        if now - self._mem_last_bank_tick >= 300:
            self._mem_last_bank_tick = now
            self._memv2.facts.tick(int(now))
            self._memv2.events.tick(int(now))

        e = state.get("e") if isinstance(state.get("e"), dict) else {}
        urge = float(state.get("urge") or 0.0)
        de_dt = 0.0
        if self._mem_prev_e and self._mem_prev_ts:
            dt_h = max(1e-6, (now - self._mem_prev_ts) / 3600.0)
            dims = set(e) | set(self._mem_prev_e)
            if dims:
                de_max = max(
                    abs(float(e.get(d, 0.0)) - float(self._mem_prev_e.get(d, 0.0)))
                    for d in dims
                )
                de_dt = de_max / dt_h
        self._mem_prev_e = dict(e)
        self._mem_prev_ts = now

        # 冻结条件：近 30 分钟有新对话内容，且（情绪尖峰 或 念头峰值），
        # 距上次冻结超过 gap。内容不足时无事可记，绝不空冻结。
        gap_ok = now - self._mem_last_freeze >= max(
            5, to_int(self._memory_cfg("freeze_gap_minutes", 30), 30)) * 60
        if not gap_ok:
            return
        has_new = (self._mem_last_content_ts > self._mem_last_freeze
                   and now - self._mem_last_content_ts <= 1800)
        if not has_new:
            return
        spike = de_dt >= float(self._memory_cfg("de_dt_spike", 2.0) or 2.0)
        if not spike and urge < 2.0:
            return
        node_id = self._memv2.on_ode_peak(
            de_dt=de_dt,
            peak_u=urge,
            e_t=max((float(v) for v in e.values()), default=0.5),
            owner=getattr(self, "_mem_last_owner", "owner") or "owner",
        )
        if not node_id:
            return
        self._mem_last_freeze = now
        _own = getattr(self, "_mem_last_owner", "owner") or "owner"

        # ----- 错峰：忙时段只排队，不花这一次钱 -----


        # 整段搬到闲时直接省一半。这里不动固结算法，只改"什么时候付钱"：
        # · 峰值判定与 on_ode_peak 照常执行（纯本地计算，不产生请求），
        # pending 节点照样落地，所以不会丢事件；

        if _qh.is_peak(now):
            self._mem_pending_nodes.append((node_id, _own, now))
            if len(self._mem_pending_nodes) > 12:
                self._mem_pending_nodes.pop(0)
            logger.info(
                "[memoryv2] 忙时段暂缓固结 %s（%s），排队 %d 条待闲时补跑",
                node_id, _qh.describe(now), len(self._mem_pending_nodes))
            return

        raw = self._mem_recent_dialogue(owner=_own)
        if not raw:
            # 兜底：该归属层在本窗口内没有消息（峰值可能由别处触发），
            # 退回不过滤。否则 raw 为空 → 固结直接 return，事件永久卡 pending。
            raw = self._mem_recent_dialogue()
        task = asyncio.create_task(
            self._mem_commit(node_id, raw, _own))
        self._mem_tasks.add(task)
        task.add_done_callback(self._mem_tasks.discard)
        logger.info(
            "[memoryv2] 情绪峰值冻结事件 %s（de/dt=%.2f h⁻¹, urge=%.2f），异步固结中",
            node_id, de_dt, urge)

    def _mem_provider(self) -> Any:
        provider_id = str(self._memory_cfg("extract_provider_id") or "").strip()
        if not provider_id and not getattr(self, "_mem_provider_warned", False):
            self._mem_provider_warned = True
            logger.warning(
                "[memoryv2] 未配置 memory.extract_provider_id：固结回落当前会话模型"
                "（长人设/think 输出会拖垮 JSON 解析）。建议指定便宜、无 think 的专用模型")
        provider = None
        try:
            if provider_id:
                getter = getattr(self.context, "get_provider_by_id", None)
                pm = getattr(self.context, "provider_manager", None)
                inst_map = getattr(pm, "inst_map", None) if pm is not None else None
                if isinstance(inst_map, dict) and inst_map and provider_id in inst_map:
                    if callable(getter):
                        provider = getter(provider_id)
            if provider is None:
                getter = getattr(self.context, "get_using_provider", None)
                if callable(getter):
                    provider = getter()
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"[memoryv2] 获取固结模型失败: {exc}")
            return None
        if provider is None or not hasattr(provider, "text_chat"):
            return None
        # 把"实际用哪个模型打分"打出来一次：配了 id 却拼错时，_mem_provider 会
        # 静默回落当前会话模型，不打印就永远看不出来（这个坑踩过）。
        if not getattr(self, "_mem_provider_logged", False):
            self._mem_provider_logged = True
            real = str(getattr(provider, "provider_config", {}).get("id", "") if isinstance(
                getattr(provider, "provider_config", None), dict) else "") or provider_id or "当前会话模型"
            logger.info("[memoryv2] 固结打分模型：%s（配置 %s）",
                        real, provider_id or "<未配置，回落>")
        return provider

    @staticmethod
    def _mem_parse_commit(raw: str) -> dict[str, Any]:
        text = re.sub(r"```[a-zA-Z]*\s*", "", str(raw or "")).replace("`", "").strip()
        start, end = text.find("{"), text.rfind("}")
        if start < 0 or end <= start:
            return {}
        try:
            data = json.loads(text[start: end + 1])
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    async def _mem_commit(self, node_id: str, raw: str, owner: str = "owner") -> None:
        """阶段二：把冻结的 pending 事件固结——一次 LLM 调用产出事件摘要 + 事实 + 重要度。
"""
        try:
            content = ""
            emotion_tag = None
            facts: list[dict[str, Any]] = []
            imp_llm = None
            provider = self._mem_provider() if raw else None
            if provider is not None:
                try:
                    resp = await provider.text_chat(
                        prompt=raw[:1200], system_prompt=_COMMIT_PROMPT, contexts=[])
                    text = str(getattr(resp, "completion_text", "") or "")
                    data = self._mem_parse_commit(text)
                    if not data:
                        self._mem_parse_fails += 1
                        logger.warning(
                            "[memoryv2] 固结 JSON 解析失败（累计 %d 次），响应头: %.120s"
                            " —— 连续出现请配置 memory.extract_provider_id",
                            self._mem_parse_fails, text[:120])
                    content = str(data.get("event") or "").strip()
                    emotion_tag = str(data.get("emotion_tag") or "").strip() or None
                    if isinstance(data.get("facts"), list):
                        facts = [f for f in data["facts"] if isinstance(f, dict)]

                    # content 是摘要正文（契约 ≤100 字）。关思考后正文塌到个位数
                    # 或 JSON 结构变简，都要能从这两行看出来。
                    try:
                        from .provider_pick import log_len as _log_len
                        _log_len("memory-consolidate-raw", text)
                        _log_len("memory-consolidate", content)
                    except Exception:  # noqa: BLE001 - 埋点不参与业务
                        pass
                    try:
                        imp_llm = float(data.get("imp"))
                    except (TypeError, ValueError):
                        imp_llm = None
                except Exception as exc:  # noqa: BLE001
                    logger.warning(f"[memoryv2] 固结模型调用失败: {exc}")
            if not content:
                # P0：模型不可用/解析失败时不把对话原文写进库——原文会经
                # "近 12h 豁免"漏进每轮 prompt。事件保持 pending（不 commit）。
                logger.warning("[memoryv2] 固结未产出摘要，事件 %s 保持 pending", node_id)
                return
            # 重要度：LLM 自评直接生效（固结 prompt 已带判定口径与一位小数约束）；
            # 规则只在 LLM 缺席/解析失败时兜底，不做 max——固结本来就由情绪/念头
            # 峰值触发，max 会把"不重要"的 LLM 判断整体抬到基线，区分度归零。
            if imp_llm is not None:
                imp_val = round(min(1.0, max(0.0, imp_llm)), 1)
            else:
                imp_val = self._mem_rule_imp(raw or content)
            # 窗口级通胀抑制：近 20 条里 ≥0.8 占比 >25% → 本条 −0.1。
            # 至少 10 条样本才触发——冷启动 3 条里 1 条 0.8（33%）不该立刻降档。
            win = self._mem_imp_hist[-20:]
            if len(win) >= 10:
                hi_ratio = sum(1 for v in win if v >= 0.8) / len(win)
                if hi_ratio > 0.25:
                    imp_val = round(max(0.0, imp_val - 0.1), 1)
                    logger.info(
                        "[memoryv2] imp 通胀抑制：近 %d 条 ≥0.8 占比 %.0f%%，本条 −0.1 → %.1f",
                        len(win), 100.0 * hi_ratio, imp_val)
            # 质量闸（P0-4）：原文兜底（含换行 / 以「鑫鑫：」「小满：」（旧「鑫鑫：」「我：」）
            # 开头的转写）
            # 或超过 100 字的摘要 → degraded，可检索但不进注入。
            # 阈值走 memory_v2.is_degraded_content 的统一口径，与 _COMMIT_PROMPT
            # 的「不超过100字」契约对齐（旧值 80 会误伤 85~100 字的合格摘要）。
            degraded = is_degraded_content(content)
            self._memv2.commit_pending(
                node_id,
                content=content,
                edge_kw=self._mem_top_grams(raw or content),
                emotion_tag=emotion_tag,
                imp=imp_val,
                degraded=degraded,
            )
            added = 0
            for f in facts[:3]:
                obj = str(f.get("o") or "").strip()
                pred = str(f.get("p") or "").strip()
                if not obj:
                    continue
                try:
                    f_imp = float(f.get("imp"))
                except (TypeError, ValueError):
                    f_imp = None
                # add_fact 内部处理合并：命中旧事实时 imp 只升不降
                # 自动抽取出来的事实按"这一轮是谁在说话"打归属层。

                # 群聊的 owner 是 group:<群号>，直接用会把主语写成"group:900000001"，
                # 所以这里优先用发言人昵称（群名片），退回去才是 QQ 号。
                _sid = str(getattr(self, "_mem_last_sender", "") or "")
                _name = str(getattr(self, "_mem_last_sender_name", "") or "").strip()
                if owner == "owner" and _sid == str(getattr(self, "owner_qid", "")):
                    subj = OWNER_NAME
                elif _name and _name != "未知":
                    subj = _name[:12]
                elif _sid:
                    subj = f"QQ{_sid}"
                else:
                    subj = str(owner).replace("qq:", "QQ")
                fid, _new = self._memv2.add_fact(
                    subject=subj, predicate=pred[:10], obj=obj[:24], weight=0.55,
                    imp=f_imp if f_imp is not None else imp_val, save=False,
                    owner=owner)
                added += 1
                # 群聊双写：群里说的话既属于这个群（公共），也属于说这句话的人（私有）。
                # 只写 group 层 → 同群任何人都能召回 A 的私事；只写个人层 → 她记不住群里的事。
                # 两处都写，注入时再按发言人取并集，才能"记得住群、又不串人"。
                sid = str(getattr(self, "_mem_last_sender", "") or "")
                if (str(owner or "").startswith("group:") and sid
                        and sid != str(getattr(self, "owner_qid", ""))):
                    try:
                        self._memv2.add_fact(
                            subject=subj, predicate=pred[:10], obj=obj[:24],
                            weight=0.55,
                            imp=f_imp if f_imp is not None else imp_val,
                            save=False, owner="qq:" + sid)
                    except Exception:  # noqa: BLE001 - 双写失败不影响主写入
                        pass

            if added:
                self._memv2.facts.save()
            # imp 滚动分布（近 100 条）：目标均值 ~0.4、≥0.8 占比 <15%
            self._mem_imp_hist.append(imp_val)
            if len(self._mem_imp_hist) > 100:
                del self._mem_imp_hist[: len(self._mem_imp_hist) - 100]
            try:  # 落盘滚动分布，跨重启看得到趋势；失败不影响主流程
                self._mem_imp_hist_path.write_text(
                    json.dumps(self._mem_imp_hist), encoding="utf-8")
            except Exception:  # noqa: BLE001
                pass
            hist = self._mem_imp_hist
            logger.info(
                "[memoryv2] 事件已固结 %s（事实 +%d, imp=%.1f；近%d条均值%.2f / ≥0.8占%.0f%%）：%.80s",
                node_id, added, imp_val, len(hist),
                sum(hist) / len(hist),
                100.0 * sum(1 for v in hist if v >= 0.8) / len(hist),
                content)
        except Exception as exc:  # noqa: BLE001 - 固结失败不影响主流程
            logger.warning(f"[memoryv2] 事件固结失败: {type(exc).__name__} {exc}")

    @staticmethod
    def _mem_rule_imp(text: str) -> float:
        """规则兜底重要度：仅在 LLM 未给出 imp（超时/解析失败）时使用。

    不再含 emotion_tag→0.7 与"几乎必中"的计划词抬档：固结本来就由
    情绪/念头峰值触发，这两条几乎必中，会把兜底值整体抬高。

"""
        t = str(text or "")
        if _RULE_IMP_STRONG_RX.search(t):
            return 0.9
        if _RULE_IMP_PLAN_RX.search(t):
            return 0.4
        return 0.2

    # ==================== 读链路：注入 ====================

    def _emotion_baseline(self):
        """情绪基线单例。落 plugin_data 下，重启后历史还在。
"""
        if EmotionBaseline is None:
            return None
        cached = getattr(self, "_eb_cache", None)
        if cached is not None:
            return cached
        try:
            # data/plugins/<pkg>/modules/memory.py → parents[3] 即 data/
            # 目录名必须跟着 STATE_DIR_NAME="shihai"（与核心共享的数据目录），
            # 不是插件包名 —— 写错会建出一个谁也不读的孤儿目录。
            root = REPO / "data"
            path = root / "plugin_data" / "shihai" / "emotion_hist.json"
            inst = EmotionBaseline(str(path))
        except Exception:  # noqa: BLE001 - 拿不到就不做相对基线，不影响注入
            return None
        self._eb_cache = inst
        return inst

    @staticmethod
    def _mem_abs_day(text: str, d) -> str:
        """把日记句里写死的"今天/今晚/今早/昨天/刚才"换成那一天的具体日期。

    于是她把昨晚的事讲成刚刚。只改**注入侧**的文本，日记落库原文不动。
    先长词后短词，避免"今晚"被"今天"的替换切坏。

"""
        s = str(text or "")
        if not s:
            return s
        if not hasattr(d, "strftime"):
            return s


        # 顺序：先长词后短词，"今天早上"先于"今天"，别让短词把长词切坏。
        for _k, _v in (("今晚", "当晚"), ("今早", "当天早上"),
                       ("今天早上", "当天早上"), ("今天", "当天"),
                       ("昨天", "前一天"), ("前天", "前两天"),
                       ("刚才", "那时"), ("刚刚", "那时")):
            if _v:
                s = s.replace(_k, _v)
        return s

    @staticmethod
    def _mem_time_anchor() -> str:
        """当前时刻的本地锚点。零 Token，纯系统时间，不经过 LLM。

    只给客观事实（几点、星期几、时段），**不带任何指令**。
    原因：说话轻重该由状态层（e / 语片）决定，锚点一旦写"说话要轻"，
    就变成两条链路同时下指令，出问题时分不清是谁的责任。

"""
        lt = time.localtime()
        wd = "一二三四五六日"[lt.tm_wday]
        h = lt.tm_hour
        if 5 <= h < 9:
            seg = "早上"
        elif 9 <= h < 12:
            seg = "上午"
        elif 12 <= h < 14:
            seg = "中午"
        elif 14 <= h < 18:
            seg = "下午"
        elif 18 <= h < 23:
            seg = "晚上"
        else:
            seg = "凌晨"
        return f"（现在是 {lt.tm_mon} 月 {lt.tm_mday} 日 周{wd} {seg} {lt.tm_hour}:{lt.tm_min:02d}）"

    async def memory_inject(self, event: AstrMessageEvent, req: Any):
        """每次 LLM 请求前：recall(当前消息) → 事实+事件拼进 system_prompt。
"""
        if not bool(self._memory_cfg("enabled", True)):
            return
        if not bool(self._memory_cfg("inject_enabled", True)):
            return
        if getattr(req, "_memory_injected", False):
            return
        group = self._experiment_group()
        if group == "a_none":
            # 对照组：一个字的记忆都不给，只有人格和会话上下文。
            req._exp_group = group
            return
        partitioned = group == "e_partitioned"
        use_dynamics = group in ("d_full", "e_partitioned")
        try:
            query = await self._memory_text(event)
            # 每轮采一次情绪样：记进滚动历史，"此刻是否不一样"靠它判。
            # 不记的话基线永远空，语音和语片就只能退回绝对值判断。
            try:
                _st = self._read_state() or {}
                _ev = float((_st or {}).get("e_dom_value") or 0.0)
                if _ev > 0:
                    _eb = self._emotion_baseline()
                    if _eb is not None:
                        # 同时打点六维历史：文字侧的相对档位要用分维 z
                        _eb.observe(_ev, e=(_st or {}).get("e"))
            except Exception:  # noqa: BLE001 - 采样失败不能影响注入
                pass
            # 注入预算：条数与单条字数可在插件配置 memory.* 里调（省 Token 旋钮）
            try:
                fact_top_n = max(1, int(self._memory_cfg("fact_top_n", FACT_TOP_N)))
                event_top_n = max(1, int(self._memory_cfg("event_top_n", EVENT_TOP_N)))
            except (TypeError, ValueError):
                fact_top_n, event_top_n = FACT_TOP_N, EVENT_TOP_N
            # ψ_O 调制检索宽度（开放性高 → 联想拉得更远，多取几条）。
            # 注意这里用"绝对映射"0.5+1.2·O，不用"以出厂值为锚的增量"：
            # 增量写法在 O=0.55 时乘数恰为 1.0，而 ψ 在运行时不演化、只有手动
            # psyche_tune 才变，于是这个维度实际上永远是 1.0——公式在、效果零。
            # 绝对映射保证出厂值下也真的多取一成多记忆，是可观测的落地。
            # O=0.55 → 1.16；O=0.30 → 0.86；O=0.90 → 1.58。
            try:
                _o = float(_psi_snapshot().get("O", 0.55))
            except (TypeError, ValueError):
                _o = 0.55
            _o_mult = max(0.5, min(1.8, 0.5 + 1.2 * _o))
            if abs(_o_mult - 1.0) > 1e-6:
                fact_top_n = max(1, int(round(fact_top_n * _o_mult)))
                event_top_n = max(1, int(round(event_top_n * _o_mult)))
                logger.debug("[psi_O] 检索宽度 ×%.2f → facts %d / events %d",
                             _o_mult, fact_top_n, event_top_n)
            # 分层检索（v5）：一个库，按 owner 分层取并集 ——
            # 全局层 = 鑫鑫 + 共同锚点（"在哪儿都是同一个人"靠它保住），
            # 会话层 = 当前这个号（私聊 qq:<号>）或这个群（group:<群号>）。
            sender_id = str(event.get_sender_id() or "")
            origin = str(getattr(event, "unified_msg_origin", "") or "")
            tag = self._mem_owner_tag(sender_id, origin)
            is_owner = tag == "owner"
            # 身份 → 权限（三层 if-else）。切换的是记忆可见度/工具范围/含糊程度，
            # 不是人格：小满对谁都是小满，只是有些话她自己决定不细说。
            mode, mode_hint, commit_block, roster_block = MODE_RESTRICTED, "", "", ""
            try:
                mode = mode_for(sender_id, self.owner_qid, self._known_ids)
                mode_hint = mode_hint_of(mode)
                # 群聊收口：群消息对全员可见，发问的即使是熟人，房间里也有别人在读。
                # 不改 mode 本身（熟人日常体验要保住，工具权限也不用降），
                # 只在规则末尾加一句，让她知道"这不是私聊"。
                if tag.startswith("group:") and mode != MODE_COMPANION:
                    mode_hint += (
                        "（注意：这是群聊，你说的每句话整个群的人都看得见，"
                        "在场的不只有眼前这个人；有不相干的人在读，"
                        "就按最严的那一档来，宁可含糊也别讲具体的人和事）")
                # 承诺只在鑫鑫通道露出：提醒永不发给承诺对象（既骚扰也会带出鑫鑫私事）
                if mode == MODE_COMPANION:
                    commit_block = self._commit.brief(tag, time.time(), 3)
                    self._commit.sweep(time.time())
                    # 注入原文留痕：只看"承诺=N 条"无法区分"有账但文本生成异常为空"，
                    # 打一行原文才能证明它真的拼进了这一轮上下文（验收第 2 层）。
                    if commit_block:
                        logger.info("[brief] injected tag=%s lines=%d :: %s",
                                    tag, commit_block.count("\n- "),
                                    commit_block.replace("\n", " | ")[:160])

                    roster_block = self._roster.brief(time.time(), 3)
                logger.debug("[identity] mode=%s tag=%s 承诺=%d 条",
                             mode, tag, commit_block.count("\n- ") if commit_block else 0)
            except Exception as exc:  # noqa: BLE001 - 权限层失败就按最严的那档走
                logger.warning(f"[identity] 权限判定失败: {type(exc).__name__} {exc}")
            # 式 (6-21)：owner 会话恒等 1，其他会话按关系强度连续门控。
            # 布尔 OWNER_LAYER_VISIBLE_TO_OTHERS 保留为**上限开关**：关掉即 w=0。
            # 群聊另加发言人自己的 qq 层：群里的话固结时会双写一份到 qq:<号>，
            # 这里取回来，她才能"记得住这个人在这群里跟我说过什么"。
            own_layer = (["qq:" + sender_id]
                         if tag.startswith("group:") and sender_id else [])
            if is_owner:
                w_vis, r_obj = 1.0, None
                owners = ["owner", tag] + own_layer
            elif not OWNER_LAYER_VISIBLE_TO_OTHERS:
                w_vis, r_obj = 0.0, None
                owners = [tag] + own_layer
            elif partitioned:
                r_obj = self._mem_relation(tag)
                w_vis = visible_weight(r_obj, False)
                owners = ["owner", tag] + own_layer
            else:
                w_vis, r_obj = 1.0, None
                owners = ["owner", tag] + own_layer
            # 相关性准入闸：只在动力学组（d/e）启用；消融纯字面组 b 不设闸，
            # 保持"普通 RAG 基线"语义。关闭 recall_gate 同样返回 None。
            admit_fact = admit_event = None
            if use_dynamics:
                admit_fact, admit_event = self._mem_recall_admit(query, _now())
            facts, events = self._memv2.recall(
                query, fact_top_n, event_top_n, use_dynamics=use_dynamics,
                owners=owners, admit_fact=admit_fact, admit_event=admit_event)
            # 共享层名额 ⌈w·K⌉：参与预算分配，不是硬剔除
            if partitioned and not is_owner:
                facts = self._mem_owner_quota(facts, quota(w_vis, fact_top_n))
                events = self._mem_owner_quota(events, quota(w_vis, event_top_n))
            pairs = self._mem_format_recall(
                facts, events,
                max(40, int(self._memory_cfg("event_content_max", EVENT_CONTENT_MAX))),
                viewer="" if is_owner else tag,
                w=w_vis,
                query=query,
            )
            # 时间线（"日子"这一维）：近三天 / 近一周 / 近半月三档，每天一句。
            # 语义召回只有 event_top_n 个名额、且 a 高的老事件长期占位，光靠它
            # 她记不住"哪几天发生过什么"；所以时序单独一块，与相关性那一块
            # 完全分开（各自的名额、各自的预算、各自的标题），不混排序。
            try:
                tl_max = max(0, int(self._memory_cfg("timeline_max_lines", 8)))
            except (TypeError, ValueError):
                tl_max = 8
            # 消融：时序块只给 c/d 组；b 组是"纯召回"对照，必须不含它。
            if group not in ("c_recall_timeline", "d_full", "e_partitioned"):
                tl_max = 0
            # 按需注入（timeline_on_demand，默认关）：用户这句里出现回溯表达

            # 轮次这块只是背景噪声，还常被她当成话题讲出来——09:52 用户只发了
            # 一个「?」，她回「昨天那事，昨天已经翻篇了」就是这个来源。
            # 主动开口不经过这里（走 _generate → provider.text_chat），不受影响。
            if tl_max and self._timeline_on_demand() and not needs_timeline(query):
                tl_max = 0
                logger.info(
                    "[memoryv2][exp:%s] 时间线按需：本轮无回溯表达，跳过时序块（query=%r）",
                    group, str(query or "")[:30])
            tl_seq: list[tuple[str, int, int]] = []
            if tl_max:
                tl_owners = [tag] if (partitioned and not is_owner) else owners
                tl_seq = self._mem_timeline(
                    tl_max, tl_owners, include_diary=(w_vis >= 0.5))
            # 相关性闸：当前消息与召回内容零字面交集时，只留豁免行兜底
            # （核心事实 / 高重要度 imp≥0.8 / 近 12h 事件）——"在干嘛"这类
            # 无字面交集的话，30 分钟前冻结的事件不该被一起掐掉。
            # 近因用 ts 判（a 只降不升，a≥0.75 几乎永不成立）。
            # 时间线行不受此闸影响（它本来就是"不管问什么都该在场"的日子维度），
            # 所以这里不早退，交给下面的总预算收口。
            if pairs:
                if not (grams(query) & grams("\n".join(t for t, _e, _o in pairs))):
                    kept = [p for p in pairs if p[1]]
                else:
                    kept = list(pairs)
            else:
                kept = []
            # 总字数预算：注入内容 ≤ inject_char_budget（默认 240 字）。
            # 豁免行（核心/高重要度/近因）优先保留，不被普通行挤出预算。
            try:
                budget = max(80, int(self._memory_cfg("inject_char_budget", 240)))
            except (TypeError, ValueError):
                budget = 240
            trimmed: list[str] = []
            trimmed_owners: list[str] = []
            used = 0
            for t, _ex, _ow in sorted(kept, key=lambda p: not p[1]):

                # 超长行把后面本该装得下的豁免行一起丢掉。首条即使超预算也
                # 保留（trimmed 为空时不 continue），保证不会空注入。
                if used + len(t) + 1 > budget and trimmed:
                    continue
                trimmed.append(t)
                trimmed_owners.append(_ow)
                used += len(t) + 1
            # 时序块独立预算：与"事实+语义事件"的 inject_char_budget 各算各的，
            # 保证加了日期维度也不会把身份事实挤掉。同一件事不许在两个块里
            # 重复讲（"事件别交叉"）：时间线行要有 ≥60% 的二元组已出现在相关块

            # 这种只有两三个词撞上的关键日子一起误杀。
            relied = grams("\n".join(trimmed)) if trimmed else set()
            tl_kept: list[tuple[str, int]] = []
            tl_used = 0
            if tl_seq:
                try:
                    tl_budget = max(0, int(self._memory_cfg("timeline_char_budget", 340)))
                except (TypeError, ValueError):
                    tl_budget = 340
                for t, _ts, tier in reversed(tl_seq):
                    tg = grams(t)
                    if relied and tg and len(tg & relied) / float(len(tg)) >= 0.6:
                        continue
                    if tl_used + len(t) + 1 > tl_budget and tl_kept:
                        break
                    tl_kept.append((t, tier))
                    tl_used += len(t) + 1
                tl_kept.reverse()
            if not trimmed and not tl_kept and not (mode_hint or commit_block or roster_block):
                return
            tl_lines = [t for t, _i in tl_kept]
            tier_counts = [sum(1 for _t, i in tl_kept if i == k)
                           for k in range(len(TIMELINE_TIERS))]
            # 被准入闸挡掉的条数（误杀核对用）；未设闸时为 0。
            gate_dropped = getattr(self, "_mem_gate_dropped", None) or {"fact": 0, "event": 0}
            logger.info(
                "[memoryv2][exp:%s] 注入记忆：相关 %d 行（事实 %d / 事件 %d）/ 时间线 %d 行"
                "（近三 %d · 近一周 %d · 近半月 %d，相关 %d 字 + 时序 %d 字；"
                "准入闸挡掉 事实%d/事件%d；obj=%s w=%.2f R=%s 共享层上限=%s）",
                group, len(trimmed), len(facts), len(events), len(tl_lines),
                tier_counts[0], tier_counts[1], tier_counts[2], used, tl_used,
                gate_dropped["fact"], gate_dropped["event"],
                tag, w_vis, ("-" if r_obj is None else "%.2f" % r_obj),
                ("-" if is_owner else str(quota(w_vis, fact_top_n))))

            self._mem_trace_entry(group, tag, w_vis, r_obj, trimmed,
                                  trimmed_owners, tl_lines)
            parts: list[str] = []
            # 时间锚点：她得知道现在是几点、星期几。必须本地取（零 Token），
            # 不能让她猜 —— 否则凌晨三点会发"早上好"、周一提醒"周末好好休息"。
            _anchor = self._mem_time_anchor()

            # 同一轮再叠一个「现在是」会让她把时间当口头禅（"现在是上午…"），
            # 也白占约 30 字符。已经有了就跳过。
            if _anchor and "（现在是" not in str(getattr(req, "prompt", "") or ""):
                parts.append(_anchor)
            if trimmed:
                parts.append("【你记得的旧事】（跟眼下这句话有关的，按相关度排；"
                             "[深层] 是你很确定的事，[可唤起] 是想起来的事，"
                             "标了「记不太清」的只说个大概）\n"
                             + "\n".join(trimmed))
            if tl_lines:
                parts.append("【这些天的片段】（按日期排，不分相关不相关，是日子的底子）\n"
                             + "\n".join(tl_lines))
            # 承诺按**时间**冒出来，不靠相似度：这是生活助理与"记忆召回"的分界线。
            if commit_block:
                parts.append(commit_block)
            # 名单提议：她自己提，不自己定；只在鑫鑫这边说
            if roster_block:
                parts.append(roster_block)
            if mode_hint:
                parts.append(mode_hint)
            # 归属声明（v5）：库是一个，但"这条是谁的"必须明说，
            # 否则模型会把别人的经历当成鑫鑫的讲出来。
            if sender_id and sender_id == str(self.owner_qid):
                who_line = "（这些记忆都是你和鑫鑫之间的，或者是鑫鑫自己的事。）"
            else:
                who_line = (f"（注意：现在跟你说话的是 QQ{sender_id}，不是鑫鑫。"
                            "没标号的记忆是鑫鑫的，别把他的经历、情绪、日程说到这个人身上；"
                            "对方问起鑫鑫的私事，就说不方便讲。）")
            block = (
                "\n".join(parts)
                + "\n" + who_line
                + "\n（以下是你记得的事——有你自己的经历，也有关于鑫鑫的事实。"
                  "带「鑫鑫」两个字的是他的事，别安到自己头上；"
                  "你自己的经历是你和他一起做过、说过的事。自然带出来就好，"
                  "别逐条复述或说「根据记忆」；问到没有的事就直说记不清，不要编造。）"
            )
            # 追加到当前消息末尾而非 system_prompt：system+历史保持恒定，
            # 才能命中模型前缀缓存（同 dafeiyu_core 表情包提示的做法）。
            req.prompt = (str(getattr(req, "prompt", "") or "") + "\n\n" + block)
            try:
                req._memory_injected = True
                req._memory_texts = trimmed + tl_lines
                req._exp_group = group
            except Exception:  # noqa: BLE001
                pass
        except Exception as exc:  # noqa: BLE001 - 注入失败不能打断对话
            # 打印异常类型：NameError 这类代码级硬错曾被吞成"记忆暂时不可用"
            logger.warning(f"[memoryv2] 注入记忆失败: {type(exc).__name__}: {exc}")

    @staticmethod
    def _mem_rel_time(ts: int) -> str:
        """相对时间**按天分桶**。

    记忆是注进 system prompt 的，这段文本一变，整段前缀缓存全废。
    旧实现按分钟/小时实时算（"23分钟前"→"24分钟前"），同一份记忆每分钟
    注入文本一字不变，跨天才翻一次页。回滚只需把下面几行换回分钟/小时。

"""


        try:
            day = datetime.fromtimestamp(float(ts or 0)).date()
        except (TypeError, ValueError, OSError):
            return "更早"
        delta = (datetime.now().date() - day).days
        if delta <= 0:
            return "今天"
        if delta == 1:
            return "昨天"
        if delta == 2:
            return "前天"
        if delta < 30:
            return f"{delta}天前"
        return day.strftime("%Y-%m-%d")

    # ==================== 时间线（"日子"这一维） ====================

    @staticmethod
    def _mem_clip(text: str, limit: int = TIMELINE_LINE_MAX) -> str:
        """按标点收口，别把一句话截在半句上（"同一个坑—"这种读起来像坏的）。
"""
        text = str(text or "").strip()
        if len(text) <= limit:
            return text
        seg = text[:limit]
        for i in range(len(seg) - 1, max(6, len(seg) // 2) - 1, -1):
            if seg[i] in "。！？；":
                return seg[: i + 1]
            if seg[i] in "，、：":
                return seg[:i]
        return seg.rstrip("，、；：—-—… ")

    def _mem_day_line(self, text: str, limit: int = TIMELINE_LINE_MAX) -> str:
        """从一篇日记里挑一句最实的话。

    取最后一节（当天夜里那篇通常是收束）的正文段落，跳过「## 12:36」这类
    时间戳行和「2026年11月10日」这类日期行，按"够长但不啰嗦"取最好的一句。
    日记是她自己的话，比事件原文干净，也自带日期。limit 由所在时间档决定。

"""
        text = str(text or "").replace("主人", OWNER_NAME).replace("宠物", SELF_NAME)
        sections = re.split(r"\n##\s*", text)
        body = sections[-1] if sections else text
        paras = [p.strip().replace("\n", " ") for p in re.split(r"\n\s*\n", body)]
        best = ""
        for p in paras:
            if len(p) < 10 or p.startswith("#"):
                continue
            if re.match(r"^(?:20\d{2}年|\d{1,2}[:：]\d{2})", p):
                continue
            if min(len(p), limit) > len(best[:limit]) or not best:
                best = p
        return self._mem_clip(best, limit)

    @staticmethod
    def _mem_tier_index(delta: int) -> int:
        """把"距今多少天"落到三档之一：0~2 → 0，3~6 → 1，7~14 → 2，更远 → -1。
"""
        for i, (edge, _w, _lim, _name) in enumerate(TIMELINE_TIERS):
            if delta < edge:
                return i
        return -1

    @staticmethod
    def _mem_tier_quota(max_lines: int) -> list[int]:
        """按系数把总条数分配到三档（最大余数法）。

    系数就是"这一档值几分名额"：近三天 1.0、近一周 0.85、近半月 0.7。
    max_lines=8 → 3 / 3 / 2；=6 → 3 / 2 / 1；=4 → 2 / 1 / 1。

"""
        weights = [t[1] for t in TIMELINE_TIERS]
        total = sum(weights) or 1.0
        raw = [max_lines * w / total for w in weights]
        quotas = [int(r) for r in raw]
        rest = max_lines - sum(quotas)
        if rest > 0:
            order = sorted(range(len(raw)), key=lambda i: raw[i] - quotas[i], reverse=True)
            for i in order[:rest]:
                quotas[i] += 1
        return quotas

    def _mem_timeline(self, max_lines: int,
                      owners=None, include_diary: bool = True
                      ) -> list[tuple[str, int, int]]:
        """近 15 天分三档取句：日记优先，事件 summary 兜底。

    三档互斥（每一天只落到一档），名额按系数分配，档内按日期由近到远等距
    抽样。返回 (行文本, ts, 档序)，整体按日期正序——这一块只讲"什么时候
    发生了什么"，不掺任何相关性排序（相关性归 recall，两块分开渲染）。

"""
        if max_lines <= 0:
            return []
        today = datetime.fromtimestamp(int(time.time())).date()
        day_rows: dict[Any, str] = {}

        # 1) 日记（主源）：一天一篇，取一句
        diary_dir = ""
        try:
            from astrbot.core.utils.astrbot_path import get_astrbot_plugin_data_path
            diary_dir = os.path.join(str(get_astrbot_plugin_data_path()),
                                     "astrbot_plugin_dafeiyu", "diary")
        except Exception:
            diary_dir = ""
        # 会话实例隔离：关系弱的人看不到她的日记，
        # 否则"昨天写了篇日记"会被当成对方也知道的共同经历。
        if diary_dir and include_diary:
            try:
                names = os.listdir(diary_dir)
            except OSError:
                names = []
            for fn in names:
                if not fn.endswith(".md"):
                    continue
                try:
                    dd = datetime.strptime(fn[:-3], "%Y-%m-%d").date()
                except ValueError:
                    continue
                if self._mem_tier_index((today - dd).days) < 0:
                    continue
                try:
                    txt = Path(diary_dir, fn).read_text(encoding="utf-8")
                except OSError:
                    continue
                line = self._mem_day_line(txt)   # 先按最宽上限挑句，分档时再收
                if line:
                    day_rows[dd] = line

        # 2) 事件兜底：哪天没写日记就用带 summary 的事件（原文仍进不了注入）
        try:
            evs = self._memv2.events.timeline(
                days=TIMELINE_TIERS[-1][0], per_day=1, owners=owners)
        except Exception:
            evs = []
        for ev in evs:
            try:
                dd = datetime.fromtimestamp(int(ev.ts or 0)).date()
            except (TypeError, ValueError):
                continue
            if dd in day_rows:
                continue
            text = (ev.summary or "").strip() or (ev.content or "").strip()
            if text:
                day_rows[dd] = text

        quotas = self._mem_tier_quota(max_lines)
        picked: list[tuple[Any, int]] = []
        for i, (_edge, _w, limit, _name) in enumerate(TIMELINE_TIERS):
            day_list = sorted((d for d in day_rows if self._mem_tier_index((today - d).days) == i),
                              reverse=True)          # 档内：近 → 远
            quota = quotas[i]
            if quota <= 0 or not day_list:
                continue
            if len(day_list) > quota:
                step = len(day_list) / float(quota)
                day_list = [day_list[int(k * step)] for k in range(quota)]
            for d in day_list:
                picked.append((d, limit))
        # 兜底：三档都没凑够时，用更早的日子补（只在时间窗内）
        if len(picked) < max_lines:
            used = {d for d, _l in picked}
            spare = [d for d in sorted(day_rows, reverse=True)
                     if d not in used and self._mem_tier_index((today - d).days) >= 0]
            for d in spare[: max_lines - len(picked)]:
                picked.append((d, TIMELINE_TIERS[-1][2]))
        if not picked:
            return []
        picked.sort(key=lambda p: p[0])
        out: list[tuple[str, int, int]] = []
        for d, limit in picked:
            text = self._mem_clip(day_rows[d], limit)
            if not text:
                continue
            try:
                ts = int(time.mktime(datetime(d.year, d.month, d.day).timetuple()))
            except (OverflowError, ValueError):
                ts = 0
            out.append((f"·{d.strftime('%m-%d')} {self._mem_abs_day(text, d)}",
                        ts, self._mem_tier_index((today - d).days)))
        return out

    @staticmethod
    def _scope_label(item_owner: str, viewer: str) -> Optional[str]:
        """④ 归属标注（注入侧、纯展示、不动落库文本）。

    职责分工：**门控决定看不看**（注入前，w/名额/脱敏），
    **标签只帮模型理解已注入内容的归属**（注入后）。

    标签必须中性、短、无指令性——写成"私人事实（请勿向他人提及）"会被模型
    当权限指令执行，反过来滑向客服腔（"抱歉我不能说"）。所以只用：
    【记忆·鑫鑫】 / 【记忆·与{对方}】 / 【记忆·群{号}】
    新信息，注入只会让她把对方说过的话复述给本人听，像自证记得，很怪。

"""
        it = str(item_owner or "owner")
        vw = str(viewer or "owner")
        is_owner_viewer = vw in ("", "owner")
        if not is_owner_viewer and it == vw:
            return None                       # 对本人不复述本人说过的话
        if it in ("", "owner"):
            return "【记忆·鑫鑫】"
        if it.startswith("group:"):
            return "【记忆·群%s】" % it[6:]
        if it.startswith("qq:"):
            return "【记忆·与%s】" % it[3:]
        return "【记忆·其他】"

    @staticmethod
    def _mem_redact(text: str) -> str:
        """兼容旧调用：等价于按 D1（陌生人档）改写。
"""
        return MemoryPlugin._mem_disclose(text, 1)

    def _mem_disclosure_level(self, viewer: str) -> int:
        """观众视角 → 披露档位。3 本人 / 2 熟人 / 1 陌生或群聊。
"""
        vw = str(viewer or "owner")
        if vw in ("", "owner"):
            return 3
        if vw.startswith("group:"):
            return 1          # 群消息全员可见，按最严档处理，不区分谁在问
        sid = vw[3:] if vw.startswith("qq:") else vw
        try:
            known = {str(x) for x in (getattr(self, "_known_ids", None) or ())}
            if sid and sid in known:
                return 2
        except Exception:  # noqa: BLE001 - 名单读不到就按最严走
            pass
        return 1

    @staticmethod
    def _mem_disclose(text: str, level: int) -> str:
        """按观众档位改写一条记忆。level>=3 原样返回。

    D2/D1 共同：去号码、去日期、所有鑫鑫专名换成「他」。
    D1 额外：纯事实型条目整条丢弃（返回空串，调用方跳过）。
    用「他」而不是「对方」：中文里「对方」在对话中指当前说话的人，

"""
        t = str(text or "")
        if not t:
            return t
        if level >= 3:
            return t
        # 号码：QQ、手机、单号都可能被拼回来反查
        t = re.sub(r"\d{6,12}", "一串数字", t)
        # 日期：具体到天会暴露作息与时间线
        t = re.sub(r"\d{4}[-/.年]\d{1,2}[-/.月]\d{1,2}日?", "某天", t)
        t = re.sub(r"\d{1,2}月\d{1,2}[日号]", "某天", t)
        t = re.sub(r"\d{4}年", "某年", t)
        # 专名：按长度从长到短替换，避免「冰裂纹的熵」被「鑫鑫」规则拆坏
        for a in OWNER_ALIASES:
            if a:
                t = t.replace(a, "他")
        # 替换后整理人称，避免「他她说」「他他」
        t = t.replace("他她", "她").replace("他他", "他")
        if level <= 1:
            # D1 只保留关系骨架：没有情感/关系词的条目一律不注入。

            # 存量事实里大量是"某天他做了某事"，既不含成绩也不含金额，但仍然是
            # 只有鑫鑫才知道的经历。陌生人档的正确口径是"白名单"而非"黑名单"。
            if not any(k in t for k in _RELATION_HINTS):
                return ""
            # 金额细节
            t = re.sub(r"\d+(?:\.\d+)?\s*元", "一笔钱", t)
        return t


    def _mem_half_life_days(self, kind: str) -> float:
        """细节半衰期（天）。事件默认 30 天、事实 90 天，配置可覆盖。

    只影响"细节完整度 d"，不影响原有 weight/activation 那套遗忘动力学——
    d 掉下去只压缩注入时的长度，不删条目、不改排序分。

"""
        key = "half_life_event_days" if kind == "event" else "half_life_fact_days"
        default = 30.0 if kind == "event" else 90.0
        try:
            val = float(self._memory_cfg(key, default) or default)
        except (TypeError, ValueError):
            val = default
        return max(1.0, val)

    def _mem_detail_ratio(self, item: Any, kind: str) -> float:
        """d(t) = d0 · 2^(-Δt / (半衰期 · S))，0~1。

    半衰期不再固定：乘上现成的 stability（imp / peak_u / recalls），
    情绪越强、被想起越多次，S 越大，细节掉得越慢 —— 这是小凌那条
    λd = λ0(1-αe)(1-βc)(1+γa) 的可落地版。
    还剩 92%，与「最先消失的是细节」正好相反。

"""
        try:
            d0 = float(getattr(item, "detail", 1.0) or 1.0)
        except (TypeError, ValueError):
            d0 = 1.0
        last = float(getattr(item, "last_update_ts", 0) or 0)
        if last <= 0:
            last = float(getattr(item, "ts", 0) or time.time())
        dt_days = max(0.0, (time.time() - last) / 86400.0)
        try:
            stab = float(item.stability())  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001 - 异形条目退回 S=1（等于固定半衰期）
            stab = 1.0
        eff_hl = self._mem_half_life_days(kind) * max(0.5, min(3.0, stab))
        try:
            return max(0.0, min(1.0, d0 * (0.5 ** (dt_days / eff_hl))))
        except (OverflowError, ZeroDivisionError):
            return 0.0

    def _mem_conf_warn_below(self) -> float:
        try:
            return float(self._memory_cfg("conf_warn_below", 0.35) or 0.35)
        except (TypeError, ValueError):
            return 0.35


    _MEM_VAGUE_WORDS = ("好像", "似乎", "大概", "可能", "记不清", "印象里",
                        "应该是", "估计", "不确定", "之类的", "差不多")

    def _mem_evidence_weight(self, item: Any) -> float:
        """证据权重 Σw：这条背后有多少能回查的原始证据（0.3~1.0）。

    1.0 = 有逐字原文（transcript_turn_id）或结构化事实（subject+obj）；
    0.6 = 有 summary 压缩句；0.3 = 只剩一句概括。

"""
        if str(getattr(item, "transcript_turn_id", "") or ""):
            return 1.0
        if str(getattr(item, "subject", "") or "") and str(getattr(item, "obj", "") or ""):
            return 1.0
        if str(getattr(item, "summary", "") or ""):
            return 0.6
        doc = str(getattr(item, "source_doc_id", "") or "")
        if doc and not doc.startswith("v1memory"):
            return 1.0
        return 0.3

    def _mem_inference_amount(self, text: str) -> float:
        """推断量：这条里有多少像是脑补补出来的（≥0，不调模型）。

    · 每个模糊词 0.15，最多计 4 个；
    · 通篇没有时间/数字/时段锚点，再加 0.3（"整件事只剩个大概"）。

"""
        body = str(text or "")
        if not body:
            return 1.0
        vague = sum(body.count(w) for w in self._MEM_VAGUE_WORDS)
        inf = 0.15 * min(4, vague)
        if not re.search(r"\d|月|日|点|周|上午|下午|晚上|凌晨|昨天|前天|今天", body):
            inf += 0.3
        return inf

    def _mem_recall_conf(self, item: Any, text: str, query: str = "") -> float:
        """召回可信度 q = Σ证据权重 / (1 + 推断量)，0~1。

    「记不太清」，让她自己也不敢说"100% 就是这样"。
    query 只用于日志对照，不参与打分。

"""
        try:
            ev = self._mem_evidence_weight(item)
            inf = self._mem_inference_amount(text)
            return max(0.0, min(1.0, ev / (1.0 + inf)))
        except Exception:  # noqa: BLE001 - 打分失败不拦注入
            return 1.0

    def _mem_format_recall(self, facts, events,
                           event_max: int = EVENT_CONTENT_MAX,
                           viewer: str = "",
                           w: float = 1.0,
                           query: str = "") -> list[tuple[str, bool, str]]:
        """召回行格式化，返回 (text, 豁免标记)。

    豁免 = 核心事实 / 高重要度（imp≥0.8）/ 近 12h 事件：
    相关性闸零交集时仍保留（"记最近的事"优先于字面重合）。
    行数不在此截断——memory_inject 按 240 字预算统一裁剪。

"""
        lvl = self._mem_disclosure_level(viewer)
        lines: list[tuple[str, bool, str]] = []
        # 群聊定会双写（group 层 + 本人 qq 层），取并集时同一条会命中两次，
        # 这里按渲染后的整行去重，否则她会把同一件事说两遍。
        seen: set[str] = set()
        for it in facts:
            it_owner = str(getattr(it, "owner", "owner") or "owner")
            scope = self._scope_label(it_owner, viewer)
            if scope is None:
                continue                      # 本人说过的话，对本人不是新信息
            tag = scope
            subj, obj = str(it.subject or ""), str(it.obj or "")
            # obj 已自带主语（"鑫鑫学业绩点…"）时不再重复拼 "鑫鑫：鑫鑫…"
            if subj and obj.startswith(subj):
                text = f"{it.predicate}{obj}" if it.predicate else obj
            elif it.predicate:
                text = f"{subj}{it.predicate}：{obj}"
            else:
                text = f"{subj}：{obj}"

            if lvl < 3:
                text = self._mem_disclose(text, lvl)
                if not text:
                    continue                  # D1 下纯事实型条目整条丢弃

            # 单条事实显示上限：存量 v1 导入的事实体常超 80 字，一条就吃掉
            # 近一半预算（240 字），把同批相关事实全挤出去。

            d = self._mem_detail_ratio(it, "fact")
            if d >= 0.6:
                cap = FACT_LINE_MAX
            elif d >= 0.35:
                cap = max(24, int(FACT_LINE_MAX * 0.6))
            else:
                cap = max(20, int(FACT_LINE_MAX * 0.35))
            if len(text) > cap:
                text = text[: cap - 1] + "…"
            # 层标签（四层识海）：核心事实＝深层种子，其余＝可唤起。
            layer = "深层" if bool(getattr(it, "is_core", False)) else "可唤起"
            text = f"[{layer}] {text}"
            q = self._mem_recall_conf(it, text, query)
            # q = 证据/(1+推断)：低就是"这条大半是后补的概括"，才标「记不太清」。
            if q < self._mem_conf_warn_below() \
                    and not bool(getattr(it, "is_core", False)):
                text += "（记不太清）"
            try:
                it.recall_conf = round(q, 3)   # 落库：下次保存时带上，用于事后核对
            except Exception:  # noqa: BLE001
                pass
            logger.debug("[memconf] fact q=%.2f d=%.2f %r", q, d, text[:40])
            line_key = tag + text
            if line_key in seen:
                continue
            seen.add(line_key)
            lines.append((line_key, bool(it.is_core or it.imp >= 0.8),
                          str(getattr(it, "owner", "owner"))))
        for ev in events:
            if not ev.content:
                continue
            # 质量闸：只拦真正的原文兜底（多行 / 带说话人前缀）。

            # 169~220 字的单行固结摘要于是整条被丢——存量 475 条里有 105 条
            # 仅因长度进不了注入，表现成"记了日记却想不起来"。这类是可用内容，
            # 按标点裁到 event_max 注入即可；degraded 字段仍留原口径，只做检索
            # 标记与归档判据（degraded 且无 summary 的 15 天后归档）。
            if is_raw_transcript(ev.content):
                continue

            d = self._mem_detail_ratio(ev, "event")
            if d >= 0.6:
                cap = event_max
            elif d >= 0.35:
                cap = max(18, int(event_max * 0.6))
            else:
                cap = max(16, int(event_max * 0.35))
            body = self._mem_clip(ev.content, cap)
            ev_owner = str(getattr(ev, "owner", "owner") or "owner")
            if lvl < 3:
                body = self._mem_disclose(body, lvl)
                if not body:
                    continue                  # D1 下纯事实型条目整条丢弃
            ev_scope = self._scope_label(ev_owner, viewer)
            if ev_scope is None:
                continue
            q = self._mem_recall_conf(ev, body, query)
            if q < self._mem_conf_warn_below():
                body += "（记不太清）"
            try:
                ev.recall_conf = round(q, 3)
            except Exception:  # noqa: BLE001
                pass
            logger.debug("[memconf] event q=%.2f d=%.2f %r", q, d, body[:40])
            ev_key = ev_scope + f"-[可唤起] 约{self._mem_rel_time(ev.ts)}：{body}"
            if ev_key in seen:
                continue
            seen.add(ev_key)
            lines.append((
                ev_key,
                bool(time.time() - float(ev.ts or 0) <= 12 * 3600 or ev.imp >= 0.8),
                ev_owner,
            ))
        return lines

    # ==================== 增删查（命令 + Web API 共用） ====================

    # ---------- E 组（自我状态分区）支撑 ----------

    def _mem_relation(self, tag: str) -> float:
        """取该对象的关系强度 R_o（不存在时按冷启动默认值建一条）。
"""
        try:
            return float(self._rel.get(tag))
        except Exception:  # noqa: BLE001
            return 0.0

    def _mem_touch(self, tag: str, origin: str, text: str, name: str = "") -> None:
        """每条入站消息：推进 z_r(o) 的互动窗与 z_s(s) 的会话情绪。
"""
        try:
            now = time.time()
            # 熟人名单：非鑫鑫的号只统计"来过几次"；鑫鑫的话才可能触发决定。
            try:
                if tag != "owner" and tag.startswith("qq:"):
                    self._roster.observe(tag[3:], text, name, now)
                elif tag == "owner":
                    _qid, _ok = self._roster.parse_decision(text)
                    if _qid and _ok is not None:
                        self._roster.decide(_qid, _ok)
                        self._known_ids = set(self._roster.known())
                        logger.info("[identity] 熟人名单更新：%s %s（现 %d 个）",
                                    _qid, "加入" if _ok else "拒绝", len(self._known_ids))
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"[identity] 名单观察失败: {type(exc).__name__} {exc}")
            v = valence_from_text(text)
            self._sess.touch(origin or tag, tag, text, v, now)
            self._rel.note(tag, v, now, text=text)  # RA_BREADTH_V1
            # 会话结束回写：空闲超时的分片把效价增量交给关系层
            for old in self._sess.rollover(now):
                self._rel.note(old["obj"], old["valence"], now)
            self._rel.set_commitment(tag, self._mem_promise(tag))
            # 承诺立账：同时有"答应词 + 时间词"才收，宁漏不脏。
            # 与上面的 c_o 标志分工：c_o 是关系层的弱信号（推进动力学），
            # 账簿是强对象（可以按时间被看见、可核验、可标记完成）。
            try:
                hit = extract_commit(text, now)
                if hit:
                    self._commit.add(tag, hit[0], hit[1], kind="promise",
                                     src=origin, due_text=hit[2])
                    logger.info("[commit] 立账 tag=%s due=%s 内容=%.40s",
                                tag,
                                ("-" if not hit[1] else
                                 time.strftime("%m-%d %H:%M", time.localtime(hit[1]))),
                                hit[0])
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"[commit] 抽取失败: {type(exc).__name__} {exc}")
            # 落盘在 touch 内部按 5 min 节流，这里不再额外写一次
        except Exception as exc:  # noqa: BLE001 - 状态层故障不打断对话
            logger.debug(f"[selfstate] 推进失败: {type(exc).__name__} {exc}")

    def memory_tick_relation(self) -> None:
        """看门狗每轮调用：关系层按 0.5h 步长推进到此刻并落盘。
"""
        try:
            self._rel.step_all()
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"[rel] 关系层推进失败: {type(exc).__name__} {exc}")

    def _mem_promise(self, tag: str) -> bool:
        """该对象是否存在未完成承诺 c_o。10 分钟缓存。
"""
        now = time.time()
        hit = self._mem_commit_cache.get(tag)
        if hit and now - hit[0] < 600:
            return hit[1]
        flag = False
        try:
            for it in self._memv2.facts.items.values():
                if str(getattr(it, "owner", "owner")) != tag:
                    continue
                if _MEM_PROMISE_RX.search(str(it.predicate or "")) \
                        or _MEM_PROMISE_RX.search(str(it.obj or "")):
                    flag = True
                    break
        except Exception:  # noqa: BLE001
            flag = False
        self._mem_commit_cache[tag] = (now, flag)
        return flag

    @staticmethod
    def _mem_owner_quota(rows, owner_quota: int):
        """共享层名额裁剪：owner 层最多留 owner_quota 条，其余层不设限。
"""
        out, used = [], 0
        for r in rows:
            if str(getattr(r, "owner", "owner")) == "owner":
                if used >= int(owner_quota):
                    continue
                used += 1
            out.append(r)
        return out

    def _mem_trace_entry(self, group: str, tag: str, w: float, r_o,
                         lines, owners, tl_lines) -> None:
        """M1/M2 采集：把本次注入的 w、R_o、逐条 owner 追加到 metrics_trace.jsonl。
"""
        try:
            rec = {"ts": int(time.time()), "group": group, "obj": tag,
                   "w": round(float(w), 3),
                   "R": None if r_o is None else round(float(r_o), 3),
                   "lines": [], "timeline": [t[:30] for t in tl_lines]}
            for t, ow in zip(lines, owners):
                rec["lines"].append({"owner": ow, "text": t[:40]})
            with open(self._mem_trace_path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
        except Exception:  # noqa: BLE001 - 采集失败不影响对话
            pass

    def _session_self_block(self, sender: str, origin: str) -> str:
        """非鑫鑫会话的自我状态块：全局底色 + 本会话强度的混合视图。

    只给"此刻的我"和"跟这个人多熟"，不含鑫鑫任何内容（具体 z_p、
    G_active、fire_pending、last_decision、共享层记忆都不出现）。

"""
        try:
            tag = self._mem_owner_tag(sender, origin)
            return session_block(self._sess.effective(origin or tag),
                                 self._mem_relation(tag))
        except Exception:  # noqa: BLE001
            return ""

    def _scene_recall_block(self, origin: str, hours: float = 6.0) -> str:
        """鑫鑫会话专用：把最近在别的会话里经历过的场面补进来。

    只给鑫鑫用。鑫鑫是数据所有者；这段若注入到别人的会话，等于把
    别人群里聊的内容转述给第三人。

"""
        try:
            return scene_recall_block(
                self._sess.recent_other(exclude_key=origin, hours=hours))
        except Exception:  # noqa: BLE001
            return ""

    def _mem_owner_tag(self, sender: str, origin: str = "") -> str:
        """归属层：鑫鑫=owner（全局层）；群=group:<群号>；其他私聊=qq:<号>。
"""
        sender = str(sender or "").strip()
        if sender and sender == str(self.owner_qid):
            return "owner"
        parts = str(origin or "").split(":")
        if len(parts) >= 3 and parts[1] == "GroupMessage" and parts[2]:
            # origin 第三段有两种写法：纯群号（napcat:GroupMessage:900000001）
            # 和「发言人QQ_群号」（qq:GroupMessage:10000003_900000001）。

            # 群里别人的话按 group:<群号> 去查永远为空，群内共享记忆直接失效。
            return "group:" + parts[2].split("_")[-1]
        return ("qq:" + sender) if sender else "owner"

    def _mem_subject(self, sender: str) -> str:
        sender = str(sender or "").strip()
        return OWNER_NAME if sender == str(self.owner_qid) else f"QQ{sender}"

    def _memory_norm(self, text: str) -> str:
        return re.sub(r"\s+", "", str(text or "")).strip("。，,.;；")[:40]

    def _memory_add(self, sender: str, text: str, weight: int = 1) -> bool:
        """写入一条事实。weight 沿用 v1 语义：1 普通 / 2 导入 / 3 手动核心。
"""
        clean = self._memory_norm(text)
        if not clean:
            return False
        w = {3: 0.85, 2: 0.6}.get(int(weight or 1), 0.5)
        _fid, added = self._memv2.add_fact(
            subject=self._mem_subject(sender), predicate="", obj=clean,
            weight=w, is_core=int(weight or 1) >= 3, imp=0.9,
            owner=self._mem_owner_tag(sender))
        return added

    def _memory_list(self, sender: str) -> list[dict[str, Any]]:
        subj = self._mem_subject(sender)
        own = self._mem_owner_tag(sender)
        rows = [it for it in self._memv2.facts.items.values()
                if it.subject == subj and str(it.owner) == own]
        rows.sort(key=lambda it: (-it.weight, -it.last_update_ts))
        return [
            {"text": f"{it.subject}{it.predicate}：{it.obj}" if it.predicate
             else f"{it.subject}：{it.obj}"}
            for it in rows
        ]

    def _memory_delete(self, sender: str, keyword: str) -> int:
        subj = self._mem_subject(sender)
        kw = str(keyword or "").strip()
        if not kw:
            return 0
        own = self._mem_owner_tag(sender)
        hits = [fid for fid, it in self._memv2.facts.items.items()
                if it.subject == subj and str(it.owner) == own
                and kw in f"{it.subject}{it.predicate}{it.obj}"]
        for fid in hits:
            self._memv2.facts.items.pop(fid, None)
        if hits:
            self._memv2.facts.save()
        return len(hits)

    def _memory_clear(self, sender: str | None = None) -> int:
        """清空事实层；sender=None 时清全部并连同情景事件一起清。
"""
        removed = 0
        if sender is None:
            removed = len(self._memv2.facts.items)
            self._memv2.facts.items.clear()
            self._memv2.facts.save()
            removed += len(self._memv2.events.items)
            self._memv2.events.items.clear()
            self._memv2.events.save()
            return removed
        subj = self._mem_subject(sender)
        own = self._mem_owner_tag(sender)
        hits = [fid for fid, it in self._memv2.facts.items.items()
                if it.subject == subj and str(it.owner) == own]
        for fid in hits:
            self._memv2.facts.items.pop(fid, None)
        if hits:
            self._memv2.facts.save()
        return len(hits)

    # ==================== 斜杠指令 ====================

    @staticmethod
    def _memory_arg(event: AstrMessageEvent, command: str) -> str:
        text = str(getattr(event, "message_str", "") or "").strip()
        index = text.find(command)
        if index >= 0:
            text = text[index + len(command):].strip()
        return text

    @filter.command("记忆")
    async def cmd_memory(self, event: AstrMessageEvent):
        arg = self._memory_arg(event, "记忆")
        sender = str(event.get_sender_id() or "")
        if arg.isdigit() and arg != sender:
            if not self._complain_is_owner(event):
                yield event.plain_result(f"只有{OWNER_NAME}能看别人的记忆。")
                return
            sender = arg
        facts = self._memory_list(sender)
        n_ev = sum(1 for ev in self._memv2.events.items.values()
                   if ev.status == "committed")
        if not facts and not n_ev:
            yield event.plain_result("我还没记住关于你的事情，多跟我说说就有了～")
            return
        lines = [f"{i}. {f.get('text')}" for i, f in enumerate(facts[:15], 1)]
        body = "我记得关于你的事：\n" + "\n".join(lines)
        if n_ev:
            body += f"\n（另外还有 {n_ev} 段最近的共同经历可以聊～）"
        yield event.plain_result(body)

    @filter.command("记住")
    async def cmd_memory_remember(self, event: AstrMessageEvent):
        arg = self._memory_arg(event, "记住")
        if not arg:
            yield event.plain_result("用法：/记住 你想让我记住的事")
            return
        sender = str(event.get_sender_id() or "")
        # 手动记的事是核心记忆：慢衰减 + 高权重
        self._memory_add(sender, arg, weight=3)
        yield event.plain_result(f"记住了：{self._memory_norm(arg)}")

    @filter.command("忘掉")
    async def cmd_memory_forget(self, event: AstrMessageEvent):
        arg = self._memory_arg(event, "忘掉")
        if not arg:
            yield event.plain_result("用法：/忘掉 关键词")
            return
        removed = self._memory_delete(str(event.get_sender_id() or ""), arg)
        if removed:
            yield event.plain_result(f"忘掉了 {removed} 条相关记忆。")
        else:
            yield event.plain_result("没找到相关的记忆。")

    @filter.command("清空记忆")
    async def cmd_memory_clear(self, event: AstrMessageEvent):
        arg = self._memory_arg(event, "清空记忆")
        if arg == "全部":
            if not self._complain_is_owner(event):
                yield event.plain_result(f"只有{OWNER_NAME}能清空所有人的记忆。")
                return
            removed = self._memory_clear(None)
            yield event.plain_result(f"已清空全部记忆（{removed} 条）。")
            return
        removed = self._memory_clear(str(event.get_sender_id() or ""))
        yield event.plain_result(f"已清空关于你的 {removed} 条记忆。")

    @filter.command("记忆帮助")
    async def cmd_memory_help(self, event: AstrMessageEvent):
        yield event.plain_result(HELP_TEXT)
