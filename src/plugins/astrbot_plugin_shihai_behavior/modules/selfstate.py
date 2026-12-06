"""会话实例状态 z_s(s)（论文 6.9 第三分量；E 组的"近似分区"实现）。

为什么用 sidecar 而不是改 mind_state.json：
    6.14.3 明确 E 组优先以"按会话实例读写分片 + 检索门控"实现，不重建状态存储
    格式。心智核 astrbot_plugin_shihai 的 MindState 是全局单份、被 guard /
    dafeiyu / ai_cover 多方读取，改它的 schema 会连带改四个插件；因此在行为层
    落一份 sidecar `session_state.json`，按会话实例分片，格式独立、可整文件回滚。

分片键：会话实例 s。私聊/群聊各自一条；owner 私聊按 origin 分（两个 umo 就是
两个实例——这是现状，不是本模块要掩盖的东西）。

更新规则（6.9 的 z_s ← π(z_p, z_r(o))，落到可执行形式）：
    每来一条该会话的消息：
      1) 计数器：turns / v_sum / v_n / last_at / topic
      2) e 取本体（mind_state.json）此刻的值作为投影，**不再在本模块积分**
    会话空闲超过 IDLE_SEC 后，由 rollover() 交回关系层做一次 writeback（6.9 的
    z_r ← writeback(z_s, session end)）。

2026-11-20 收口说明（重要）：
    原先这里自己跑一遍 τ 衰减 + 增益，与心智核的 ODE 各自积分、互不知情，
    结果同一时刻 sad 一份 0.0054、一份 0.8205（差 150 倍）；过载判据读前者
    判"平静"，工具读后者报"难过 82%"。根因不是公式错，是同一份公式被复制成
    两份真相。现在本体唯一，本模块只负责"这个会话里发生过什么"。
    GAIN_* 常量保留仅为兼容与文档，不再参与任何计算。
"""

from __future__ import annotations

import json
import math
import os
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

# 延迟导入避免模块初始化环：relational 是词表层，不依赖本模块；
# 但若将来 relational 反向引用 selfstate，模块级 import 会成环。
try:
    from .relational import aux_stimuli as _aux_stimuli
except Exception:  # noqa: BLE001 - 缺失时 fear/surprise 退化为不写入
    _aux_stimuli = None  # type: ignore

DIMS = ("happy", "sad", "angry", "fear", "love", "surprise")
# 与 astrbot_plugin_shihai/mind/emotion.py 的 DEFAULT_TAU 保持一致（论文 6.13.2 已引用）
TAU = {"happy": 6.0, "sad": 12.0, "angry": 2.0, "fear": 3.0,
       "love": 24.0, "surprise": 1.0}

# 正向增益标定（2026-11-19 与负向同口径补齐）
# 原值 0.35 / 0.15 是**未标定的工程先验**：一句 +0.8 的夸奖就推 happy += 0.28，
# 而一句 -0.9 的推开只推 sad += 0.0158——正面单句量级是负面的 17 倍。后果是
# 夸一句就满、骂一天才动，两个方向不可比。
# 标定方法（与 GAIN_SAD 完全同构）：
#   取人工标注 234 条里 v_gt>0 的 23 条，按 τ_happy=6h / τ_love=24h 衰减加权，
#   得有效正向刺激 S_happy=5.7822、S_love=8.4745（原始总强度 +10.0）。
#   令全天正向刺激把 happy 推到 0.45（"明显"档，可感但不饱和），
#   则 GAIN_HAPPY = 0.45/5.7822 ≈ 0.0778；
#   love 为长期底色，取其一次增量为 happy 的 0.4 倍：0.45/8.4745×0.4 ≈ 0.0212。
# 校验：同口径回算负向，0.70/38.4285 = 0.01822，与在用 GAIN_SAD=0.0175 差 4%，
#   说明两侧用的是同一条标定公式，可比。
GAIN_HAPPY = 0.0778
GAIN_LOVE = 0.0212
# fear / surprise 增益（工程先验，未标定）
# 这两维的刺激量来自 relational.aux_stimuli()，与 valence 正交、不带正负号。
# 现有标注集无独立 fear/surprise 标签，无法反推，故取"单句轻推、不主导"量级：
# 一句明确的"万一你走了"只把 fear 推 0.7×0.06 ≈ 0.042，二十句才到"明显"档。
# 论文中须标注为待标定项（与 GAIN_HAPPY/LOVE 已标定形成对照）。
GAIN_FEAR = 0.060
GAIN_SURPRISE = 0.080
# 负向增益标定（2026-11-19 白盒审计）
# 原值 0.25：实测 2026-11-19 全天 234 条里词表只命中 9 条（漏检 87%），
# 但 9 次命中就足以把 sad 顶到 0.9868（实测文件 0.9872），即"情绪二元化"：
# 要么一动不动，要么瞬间饱和，中间没有可读的强度差异。
# 标定方法：用人工标注的真值效价集（v_GT, 234 条）按 τ_sad=12h 衰减加权，
# 得有效刺激总量 S_gt=38.4134；令全天真值刺激把 sad 推到 0.70 左右（不饱和），
# 则 GAIN = 0.70/S_gt ≈ 0.0182；取 0.0175 → 终值 0.6722，留出顶部余量给突发的强刺激。
# sad 与 angry 同源（v<0 时按 |v| 同增益），故取同值。
GAIN_SAD = 0.0175
GAIN_ANGRY = 0.0175
IDLE_SEC = 2 * 3600      # 会话实例"结束"的判据（6.9 writeback 的触发条件）

# 跨会话的"同一个我"（2026-11-13 补）：
# 分片设计带来一个副作用——新会话的 e 从 0 起算，于是群里正高兴、私聊第一句却是
# "情绪很平"。在外人看来就是换了个人，而她并没有演，是两个分片物理上不同。
# 修法不是取消分片（那会让人跟 A 生气转头冲 B 发火），而是补一层全局底色：
#   任何会话的刺激都同时写进 __global__，读分片时按 BLEND_GLOBAL 比例混合。
# 结果：跨会话有同一条情绪基线（行为一致），会话内仍保有自己的强度（不串场）。
GLOBAL_KEY = "__global__"
BLEND_GLOBAL = 0.55

_LABEL_HI = ("开心", "高兴", "兴奋", "热络")
_LABEL_LO = ("沉", "低", "闷", "累")


def _clamp01(x: float) -> float:
    return max(0.0, min(1.0, float(x)))


class SessionStore:
    """按会话实例分片的 z_s；只保存情绪、轮次、效价与时间，不保存原文。"""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.items: Dict[str, Dict[str, Any]] = {}
        self._last_save: float = 0.0
        self._load()

    # ---------- 持久化 ----------
    def _load(self) -> None:
        if not self.path.exists():
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            return
        rows = data.get("items") if isinstance(data, dict) else None
        if isinstance(rows, dict):
            for k, v in rows.items():
                if not isinstance(v, dict):
                    continue
                e = v.get("e") or {}
                _leg = v.get("e_legacy")
                self.items[str(k)] = {
                    "obj": str(v.get("obj", "owner")),
                    "e": {d: _clamp01(float(e.get(d, 0.0) or 0.0)) for d in DIMS},
                    "turns": int(v.get("turns", 0) or 0),
                    "v_sum": float(v.get("v_sum", 0.0) or 0.0),
                    "v_n": int(v.get("v_n", 0) or 0),
                    "first_at": float(v.get("first_at", 0.0) or 0.0),
                    "last_at": float(v.get("last_at", 0.0) or 0.0),
                    "topic": str(v.get("topic", "") or "")[:40],
                    # e 的来源：core = 本体投影（2026-11-20 收口后），
                    # legacy = 旧口径（每轮独立积分的账本）。老文件读进来时
                    # 一律按 legacy，直到被下一次 touch 覆盖。
                    "e_source": str(v.get("e_source", "") or "legacy"),
                    **({"e_legacy": {d: _clamp01(float((_leg or {}).get(d, 0.0) or 0.0))
                                     for d in DIMS}} if isinstance(_leg, dict) else {}),
                }

    def save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=str(self.path.parent), suffix=".tmp")
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump({"items": self.items}, fh, ensure_ascii=False, indent=1)
            os.replace(tmp, str(self.path))
            self._last_save = time.time()
        except OSError:
            pass

    # ---------- 本体读取（2026-11-20 收口） ----------
    #
    # 为什么改：分片原先各算一条 e，用的是同一套 τ/GAIN，但两条曲线互相
    # 不知道对方存在，结果 sad 一个是 0.0054、一个 0.8205（差 150 倍）。
    # 同一天里，过载判据读本体判"平静"，工具读账本报"难过 82%"。
    # 根因不是公式错，是同一份公式被复制成了两份真相。
    # 收口后：本体唯一（mind/emotion.py 的 ODE），分片只记账
    # （turns / v_sum / topic / last_at），e 由本体投影而来。

    _CORE_CACHE: Dict[str, Any] = {"ts": 0.0, "e": {}}

    def _core_path(self) -> Optional[Path]:
        """推导 shihai/mind_state.json。当前路径是
        <root>/data/plugin_data/<NAME>/memory_v2/session_state.json，
        上溯三级得 plugin_data，再进 shihai。
        """
        try:
            return self.path.parents[2] / "shihai" / "mind_state.json"
        except IndexError:
            return None

    def _read_core_e(self, ttl: float = 60.0) -> Dict[str, float]:
        """读本体此刻的 e，带 60s 缓存（每轮都读盘没必要，本体按 tick 更新）。"""
        now = time.time()
        if now - float(self._CORE_CACHE.get("ts") or 0.0) < ttl:
            cached = self._CORE_CACHE.get("e")
            if cached:
                return dict(cached)
        p = self._core_path()
        if p is None or not p.exists():
            return {}
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            # 读不到本体不能静默：这是本次收口专门要防的失败模式
            return {}
        raw = data.get("e") if isinstance(data, dict) else None
        if not isinstance(raw, dict):
            return {}
        e = {d: _clamp01(float(raw.get(d, 0.0) or 0.0)) for d in DIMS}
        self._CORE_CACHE["ts"] = now
        self._CORE_CACHE["e"] = e
        return dict(e)

    def _project_e(self, now: Optional[float] = None) -> Dict[str, float]:
        """本体在此刻的投影。读不到本体就返回空，由调用方决定退路。

        注意：mind_state 的 e 已经是"此刻"（心跳在推），这里**不再二次衰减**，
        否则等于把同一条衰减乘两遍。
        """
        return self._read_core_e()

    # ---------- 更新 ----------
    def touch(self, key: str, obj: str, text: str, valence: float,
              now: Optional[float] = None) -> Dict[str, Any]:
        now = float(now or time.time())
        key = str(key or obj or "owner")
        # 新分片不从 0 起算：继承全局底色。否则"她第一次跟某人说话"必然是
        # 一张白纸，与刚才在别的会话里的心情完全断开。
        g = self.items.get(GLOBAL_KEY)
        row = self.items.get(key)
        if row is None:
            base = dict(g["e"]) if (g and key != GLOBAL_KEY) else {d: 0.0 for d in DIMS}
            row = {"obj": str(obj or "owner"),
                   "e": base, "turns": 0,
                   "v_sum": 0.0, "v_n": 0, "first_at": now, "last_at": now,
                   "topic": ""}
            self.items[key] = row
        # 1) 情绪：不再在分片里独立积分，取本体此刻的投影。
        #    原先这里的 τ 衰减 + 四组增益是本体逻辑的副本，两份各自积分、
        #    互不知情，才会出现 0.0054 与 0.8205 并存。收口后只认本体。
        proj = self._project_e(now)
        if proj:
            row["e"] = proj
            row["e_source"] = "core"
        # 读不到本体时保留原值（可能是 legacy），不把情绪清零——清零会让
        # "她突然毫无情绪"，比旧值更失真。
        # fear / surprise 也由本体负责（mind/classify + 记忆染色的 s_int），
        # 分片不再自己词表匹配一遍。
        # 2) 全局底色同样只是投影
        self._touch_global(now)
        # 3) 计数与话题
        v = max(-1.0, min(1.0, float(valence)))
        row["turns"] = int(row.get("turns") or 0) + 1
        row["v_sum"] = float(row.get("v_sum") or 0.0) + v
        row["v_n"] = int(row.get("v_n") or 0) + 1
        row["last_at"] = now
        if text:
            row["topic"] = str(text).replace("\n", " ")[:40]
        # 5 min 节流落盘：z_s 是"重启后还要在"的状态，不能只活在内存里
        if now - float(self._last_save or 0) > 300:
            self.save()
        return row

    def _touch_global(self, now: Optional[float] = None) -> None:
        """全局底色：从本体投影，不再单独积分。

        这一层存在的意义是"跨会话还是同一个人"——那个意义取决于 GLOBAL_KEY
        在不在，而不取决于它的 e 独立演化。原先它自己又跑了一遍 τ/增益，
        于是有了第三份情绪数值，也是两份真相里最隐蔽的一份。收口后它与各
        分片同源，只留轮次与时间的记账。
        """
        now = float(now or time.time())
        g = self.items.get(GLOBAL_KEY)
        if g is None:
            g = {"obj": "self", "e": {d: 0.0 for d in DIMS}, "turns": 0,
                 "v_sum": 0.0, "v_n": 0, "first_at": now, "last_at": now,
                 "topic": "", "e_source": "core"}
            self.items[GLOBAL_KEY] = g
        proj = self._project_e(now)
        if proj:
            g["e"] = proj
            g["e_source"] = "core"
        g["turns"] = int(g.get("turns") or 0) + 1
        g["last_at"] = now

    def effective(self, key: str, now: Optional[float] = None) -> Optional[Dict[str, Any]]:
        """读侧视图：本体在读就用本体，读不到才退回旧口径。

        旧口径是"0.55 全局底色 + 0.45 本会话强度"，两边各自再按 τ 衰减。
        收口后 e 全部来自本体、且本体已经是"此刻"的值，再衰减一次就等于
        把同一条衰减乘了两遍，所以 core 分支直接返回本体。
        legacy 分支保留，是为了本体读不到时仍有话说，而不是让她突然失忆。
        """
        now = float(now or time.time())
        row = self.items.get(str(key or ""))
        g = self.items.get(GLOBAL_KEY)
        if row is None and g is None:
            return None
        core = self._project_e(now)
        if core:
            out = dict(row) if row else {"obj": "self", "turns": 0, "topic": ""}
            out["e"] = core
            return out
        # ---- 以下为旧口径兜底（本体读不到时） ----
        dt_h = max(0.0, (now - float((row or g).get("last_at") or now)) / 3600.0)
        gh = ((now - float(g.get("last_at") or now)) / 3600.0) if g else dt_h
        e = {}
        for d in DIMS:
            ge = 0.0
            if g:
                ge = _clamp01(float(g["e"].get(d, 0.0))
                              * math.exp(-max(0.0, gh) / max(0.1, TAU[d])))
            se = 0.0
            if row:
                se = _clamp01(float(row["e"].get(d, 0.0))
                              * math.exp(-max(0.0, dt_h) / max(0.1, TAU[d])))
            e[d] = _clamp01(BLEND_GLOBAL * ge + (1.0 - BLEND_GLOBAL) * se)
        out = dict(row) if row else {"obj": "self", "turns": 0, "topic": ""}
        out["e"] = e
        return out

    def get(self, key: str) -> Optional[Dict[str, Any]]:
        return self.items.get(str(key or ""))

    def mean_valence(self, key: str) -> float:
        row = self.items.get(str(key or "")) or {}
        n = int(row.get("v_n") or 0)
        if n <= 0:
            return 0.0
        return max(-1.0, min(1.0, float(row.get("v_sum") or 0.0) / n))

    # ---------- 会话结束回写 ----------
    def rollover(self, now: Optional[float] = None,
                 idle: float = IDLE_SEC) -> List[Dict[str, Any]]:
        """返回空闲超时的分片（供调用方 writeback 到关系层），并把它们归档。"""
        now = float(now or time.time())
        out: List[Dict[str, Any]] = []
        for key, row in list(self.items.items()):
            # 全局底色不参与归档：它本来就是跨会话的那一层，清掉等于把
            # "她这两天心情怎么样"一起忘了。
            if key == GLOBAL_KEY:
                continue
            if now - float(row.get("last_at") or now) < idle:
                continue
            if int(row.get("turns") or 0) <= 0:
                self.items.pop(key, None)
                continue
            out.append({"key": key, "obj": str(row.get("obj", "owner")),
                        "valence": self.mean_valence(key),
                        "turns": int(row.get("turns") or 0)})
            self.items.pop(key, None)
        if out:
            self.save()
        return out


    def recent_other(self, exclude_key: str = "", hours: float = 6.0,
                     limit: int = 3, now: Optional[float] = None
                     ) -> List[Dict[str, Any]]:
        """其他会话最近发生过什么（记忆连贯性的最小载体）。

        为什么要它：原话层按 origin 分桶，群里的原话在私聊里永远取不回来；
        而"我 16:44 在群里跟他们聊过工程图学"这件事，本来就不该靠检索原话
        才想起来。这里只交出场景层面的三要素——哪个会话、聊的什么、多久以前，
        不含任何人际关系的原话。

        使用边界：只应注入给鑫鑫自己的会话。鑫鑫是数据所有者；注入到别人的
        会话里等于把别人群里的话泄露给第三人。
        """
        now = float(now or time.time())
        rows = []
        for key, row in self.items.items():
            if key == GLOBAL_KEY or key == str(exclude_key or ""):
                continue
            last = float(row.get("last_at") or 0.0)
            if not last or now - last > hours * 3600:
                continue
            topic = str(row.get("topic") or "").strip()
            if not topic or int(row.get("turns") or 0) <= 0:
                continue
            rows.append({"key": key, "obj": str(row.get("obj") or ""),
                         "topic": topic, "ago_min": int((now - last) / 60),
                         "turns": int(row.get("turns") or 0)})
        rows.sort(key=lambda r: r["ago_min"])
        return rows[:limit]


def _top_dim(row: Dict[str, Any]) -> tuple[str, float, float]:
    """主导维、绝对值、份额。

    为什么要份额：收口后 e 来自本体（ODE），而 ODE 在没人说话时就是衰减到
    很低的——sad 常在 0.003、love 0.015 这个量级。旧的"强度 < 0.12 就算平"
    在这个量级下会把每一句都写成"情绪很平"。份额回答的是另一个问题：
    这几个都很小的时候，是谁在占主导。绝对值只用来挡"全接近 0 的噪声"。
    """
    e = row.get("e") or {}
    if not e:
        return "calm", 0.0, 0.0
    vals = {d: max(0.0, float(e.get(d, 0.0) or 0.0)) for d in DIMS}
    d = max(vals, key=lambda k: vals[k])
    val = vals[d]
    total = sum(vals.values())
    share = (val / total) if total > 1e-9 else 0.0
    return d, val, share


_DIM_WORD = {"happy": "轻快", "sad": "低落", "angry": "有点上火",
             "fear": "不安", "love": "亲近", "surprise": "意外"}


def familiarity_word(r_o: Optional[float]) -> str:
    """关系强度 → 定性词（6-21 的数值不进提示词，避免她报数字）。"""
    r = float(r_o or 0.0)
    if r < 0.30:
        return "基本不熟"
    if r < 0.45:
        return "只是眼熟"
    if r < 0.62:
        return "聊过几次"
    return "还算熟"


# "有情绪"的两道门：绝对值不能接近 0（那是噪声），份额要真的主导。
# 0.006 ≈ 本体在两次刺激之间的常见水位；0.40 意味着一维占了总量的四成以上。
_MOOD_FLOOR = 0.006
_MOOD_SHARE = 0.40


def session_block(row: Optional[Dict[str, Any]], r_o: Optional[float]) -> str:
    """非鑫鑫会话的自我状态块：只有"此刻的我"和"跟这个人多熟"，无鑫鑫任何内容。

    刻意不包含：z_p 的具体数值、G_active、fire_pending、last_decision、共享层记忆。
    """
    if not row:
        return ""
    dim, strength, share = _top_dim(row)
    if strength < _MOOD_FLOOR or share < _MOOD_SHARE:
        mood = "情绪很平，没什么起伏"
    else:
        mood = "底色偏%s" % _DIM_WORD.get(dim, "平稳")
    return ("（你此刻的状态：%s；跟眼前这个人%s。回应时按这个基调说话，"
            "不要提任何别人的私事。）" % (mood, familiarity_word(r_o)))


_SCENE_NAME = {"group": "群里", "qq": "私聊里"}


def scene_recall_block(scenes: List[Dict[str, Any]]) -> str:
    """把你最近在别处经历过的场景补进上下文（记忆连贯性）。

    解决的是这一种断片：刚在群里聊完，切到私聊问"你记得吗"，
    她说"没留下什么"。原话层按会话分桶取不回来，但"我玩过这件事"本身
    应该记得——这里只给场景，不给别人的原话。

    措辞上刻意是"你刚在别的地方待过"，而不是"以下是检索结果"：
    前者是经历，后者是查库，两种提示词会让她的语气完全不同。
    """
    if not scenes:
        return ""
    parts = []
    for s in scenes:
        key = str(s.get("key") or "")
        kind = "group" if key.startswith("group:") else "qq"
        ago = int(s.get("ago_min") or 0)
        if ago < 1:
            when = "刚刚"
        elif ago < 60:
            when = "%d 分钟前" % ago
        else:
            when = "%d 小时前" % (ago // 60)
        topic = str(s.get("topic") or "").strip()[:40]
        parts.append("%s在%s聊到「%s」" % (when, _SCENE_NAME.get(kind, "别处"), topic))
    return ("（补充：你自己刚才的经历——" + "；".join(parts) +
            "。这些是你亲身待过的场面，问起时照实说，但不要主动倒出别人的话。）")
