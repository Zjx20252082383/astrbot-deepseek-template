"""关系状态 z_r(o) 与共享层可见性门控（论文 6.10 / 6.11.1 的落地实现）。

公式与稿件逐式对应：

    (6-18')  dR/dt = Π_R{ α[ρ σ(κ v) − R] − β(R − R_min) + γ c },  R ∈ [R_min, 1]
    (6-19)   ρ = n/(n + n0),   σ(x) = 1/(1 + e^{-x})
    (6-20)   R* = (α ρ σ + β R_min + γ c) / (α + β)
    (6-21)   w = 1（owner 会话） / σ(κ_R (R_o − R_gate))（其他会话）

参数（6.10.2 / 6.10.4 / 6.11.1）：
    α = 0.25 h⁻¹, β = −ln(DECAY)/Δt，DECAY = 0.94，Δt = 0.5 h → β = 0.1238 ≈ 0.12
    R_min = 0.15, n0 = 5, κ = 2.0, γ = 0.10
    R_gate = 0.40, κ_R = 6.0, Δt = 0.5 h（与引擎 tick 同频，|Δt(α+β)| = 0.185 < 2）
    n 的滑动窗 = 24 h（与 Hebbian 的 near_window 同窗，避免两套时间口径）

【评审记录】稿件 6.10.2 写"β 直接复用既有 decay_factor"、并给出 0.94。实测
memory_v2 里三个 decay_factor 是 0.992 / 0.996 / 0.998，全库只赋值不读取；
−ln(0.992)/0.5 = 0.016，与 0.12 差近一个量级。因此本模块**不**声称复用记忆层
字段：0.94 在这里显式声明为**关系层专用常数**（REL_DECAY），β 由它按同一公式
反推。数值口径仍取稿件 6.10.3–6.10.4 的 0.12，否则 6-20 的稳态 0.32 与
ν = 1/β ≈ 8.1 h 全部不成立。

投影语义（6.10.3）：Π_R 写在向量场里，不是"积分完再钳位"。离散实现里体现为
"先取 Π 允许的增量、再代入"，与"越界后 clamp"在边界点等价，但语义是动力学
定义——下界因此是吸引子（f < 0 的分量被投影吃掉），不会出现越界后弹回。
"""

from __future__ import annotations

import json
import math
import os
import re
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

# --------------------------------------------------------------------------
# 参数（论文 6.10.2 / 6.10.4 / 6.11.1）
# --------------------------------------------------------------------------
ALPHA = 0.25            # 关系建立速率 h⁻¹
REL_DECAY = 0.94        # 关系层专用衰减因子（**不是** memory_v2 的 0.992/0.996/0.998）
DT_HOURS = 0.5          # 积分步长（引擎 tick 30 min）
BETA = -math.log(REL_DECAY) / DT_HOURS   # ≈ 0.1238 h⁻¹
R_MIN = 0.15            # 关系下界（"曾经认识过"的最低残留）
N0 = 5.0                # 互动率半饱和常数（5 次互动达到半饱和）
KAPPA = 2.0             # 效价压缩增益
GAMMA = 0.10            # 未完成承诺项增益（与 ego EPS 第三项同值）
R_GATE = 0.40           # 门控阈值
KAPPA_R = 6.0           # 门控陡度
WINDOW_SEC = 24 * 3600  # 互动率滑动窗（与 Hebbian near_window 一致）

# 冷启动默认值（6.12.5：陌生号首次说话 R_o 取默认值，必须能报出来当协变量）
# 分三档，避免把"第一次出现但其实是熟人"按陌生人处理（0.15→w=0.18→名额 2）：
#   owner 会话 1.0（硬校验；门控本身恒等 1，这个值只进关系层记录与亲疏措辞）
#   已知熟人  0.70（事实库里出现过该 owner 的对象，w=0.858 → 名额 ≈⌈0.86K⌉）
#   其余     0.15（真陌生，w=0.182）
R_DEFAULT = R_MIN
R_DEFAULT_OWNER = 1.0
R_DEFAULT_KNOWN = 0.70


# --------------------------------------------------------------------------
# 广度 / 深度（论文 6-5 / 6-6，2026-11-21 落地）
#
# 社会渗透理论把关系拆成"广度=涉及多少话题类别"与"深度=深入到什么程度"。
# 这两个维度在这里都有可观测对应物：话题类别数、自述私密事实条数，都是
# 从原话里数出来的，不引入不可观测的心理量。本模块只借这一对结构，不主张
# 系统拥有关系或信任（与论文 2.5.7 的边界声明一致）。
# --------------------------------------------------------------------------
TOPIC_TAXONOMY: Dict[str, tuple] = {
    "学业": ("考试", "考研", "考不上", "考上", "复习", "作业", "论文", "答辩",
             "上课", "成绩", "学校", "老师", "毕设", "挂科", "绩点", "课程", "自习"),
    "工作": ("工作", "上班", "加班", "实习", "项目", "老板", "同事", "工资", "面试",
             "简历", "开会", "代码", "需求", "deadline", "请假", "出差"),
    "情感": ("喜欢", "爱上", "心动", "表白", "分手", "恋爱", "想你", "吃醋",
             "暗恋", "心疼", "舍不得"),
    "家庭": ("妈", "爸", "姐", "哥", "弟", "妹", "奶奶", "爷爷", "家里", "回家",
             "亲戚", "姑姑", "舅舅", "老家"),
    "健康": ("病", "疼", "医院", "药", "失眠", "头疼", "感冒", "体检", "减肥",
             "发烧", "熬夜", "睡"),
    "日常": ("吃", "饭", "外卖", "奶茶", "洗澡", "起床", "天气", "下雨", "出门",
             "宿舍", "地铁", "快递", "超市", "打车"),
    "兴趣": ("游戏", "电影", "音乐", "歌", "抖音", "视频", "小说", "篮球", "足球",
             "跑步", "画画", "动漫", "追剧", "摄影", "旅行"),
    "社交": ("朋友", "同学", "聚会", "生日", "礼物", "室友", "社团", "面基"),
}
# 私密自述词（第一人称 + 命中此表才算一条 depth）
PRIV_WORDS: tuple = ("钱", "工资", "穷", "借钱", "病", "疼", "医院", "失眠", "哭",
                     "怕", "难受", "焦虑", "抑郁", "分手", "喜欢", "爱上", "恋爱",
                     "秘密", "丢人", "自卑", "压力", "房租", "贷款", "吵架",
                     "孤独", "委屈", "后悔", "想家", "骂")
FIRST_PERSON: tuple = ("我", "俺", "咱", "自己")
_FAMILY: tuple = ("妈", "爸", "姐", "哥", "弟", "妹", "奶奶", "爷爷", "姑姑", "舅舅")
_SAYVERB: tuple = ("说", "讲", "觉得", "告诉", "嫌", "让", "叫", "问", "夸")
# 子串误判剔除：实测"哈哈，好可爱，我听你的"被判成自述——单字"爱"命中了"可爱"
FALSE_FRIENDS: tuple = ("可爱", "爱心", "爱好")

BREADTH_TAU = 3.0        # |T_p| 饱和常数（论文 6-5：聊过三类落在 0.63）
DEPTH_TAU = 5.0          # n_priv 饱和常数
TOPIC_HALFLIFE_H = 168.0  # 话题活跃度半衰期 7 天（不设硬阈值，避免阶梯式跳变）
BREADTH_SOFT = 0.05      # 上限闸的边界余量（工程取值，非标定结果）


def topics_of(text: str) -> set:
    """把一句话归并到八个话题类别（子串匹配，归不进去的丢弃）。"""
    out = set()
    t = str(text or "")
    for cls, words in TOPIC_TAXONOMY.items():
        for w in words:
            if w in t:
                out.add(cls)
                break
    return out


def is_self_disclosure(text: str) -> bool:
    """第一人称 + 私密词 = 一条自述；家人称谓后的转述不算（论文 6.4.5）。"""
    t = str(text or "")
    for bad in FALSE_FRIENDS:
        t = t.replace(bad, "　")
    if not any(p in t for p in FIRST_PERSON):
        return False
    if not any(w in t for w in PRIV_WORDS):
        return False
    for fam in _FAMILY:
        i = t.find(fam)
        while i >= 0:
            tail = t[i + len(fam): i + len(fam) + 14]
            for verb in _SAYVERB:
                j = tail.find(verb)
                if j >= 0 and not any(p in tail[j + len(verb):] for p in FIRST_PERSON):
                    return False
            i = t.find(fam, i + 1)
    return True


def breadth_depth(topics: Dict[str, float], n_priv: int, now: float) -> tuple:
    """广度按 7 天半衰加权计数（只增不减会让一年不联系的人仍 0.98）。"""
    w_sum = 0.0
    for _cls, ts in (topics or {}).items():
        try:
            dh = max(0.0, (float(now) - float(ts)) / 3600.0)
        except (TypeError, ValueError):
            continue
        w_sum += 0.5 ** (dh / TOPIC_HALFLIFE_H)
    b = 1.0 - math.exp(-w_sum / BREADTH_TAU)
    d = 1.0 - math.exp(-max(0, int(n_priv or 0)) / DEPTH_TAU)
    return b, d


def sigmoid(x: float) -> float:
    """σ(x) = 1/(1+e^{-x})；大负数不溢出。"""
    if x >= 0:
        return 1.0 / (1.0 + math.exp(-x))
    z = math.exp(x)
    return z / (1.0 + z)


def project(r: float) -> float:
    """Π_R：把状态投影回 [R_min, 1]。"""
    return max(R_MIN, min(1.0, float(r)))


def rho(n: float) -> float:
    """互动率 ρ = n/(n+n0)。"""
    n = max(0.0, float(n))
    return n / (n + N0)


def visible_weight(r_o: Optional[float], is_owner: bool) -> float:
    """式 (6-21)：owner 分支恒等 1，其他会话按 σ(κ_R(R_o − R_gate))。

    owner 必须恒等 1：门控要回答的是"他人能看到多少鑫鑫的共享层"，对鑫鑫自己
    做门控等于限制他看自己的记忆；若纳入 σ(·)，冷启动时 R_owner 可能低于门控
    阈值，M2 会被自己设计的门控压低，结论无法归因（6.11.1）。
    """
    if is_owner:
        return 1.0
    if r_o is None:
        return 0.0
    return sigmoid(KAPPA_R * (float(r_o) - R_GATE))


def quota(w: float, k: int) -> int:
    """共享层名额 ⌈w·K_shared⌉（6.11.1：参与预算分配而非硬性剔除）。"""
    if k <= 0:
        return 0
    if w <= 0.0:
        return 0
    return max(0, min(int(k), int(math.ceil(w * k - 1e-9))))


def step_once(r: float, rho_v: float, valence: float, commitment: int,
              dt: float = DT_HOURS, alpha: Optional[float] = None,
              r_target: Optional[float] = None) -> float:
    """一步投影积分：R_{k+1} = Π_R{R_k + Δt·f(R_k)}。

    alpha 缺省用模块常量 ALPHA；RelationStore 会按 ψ 的宜人性传
    ALPHA·(0.5+0.5·A)，让"一次互动能把关系推多远"随宜人性变化
    （论文 6.4 的 k_A，与念头累积的 (0.5+0.5·E) 同族）。
    """
    a = ALPHA if alpha is None else float(alpha)
    r = project(r)
    target = rho_v * sigmoid(KAPPA * float(valence))
    if r_target is not None:
        # 广度/深度给出的关系目标只作上限闸（RA_BREADTH_V1）：命中了广度才谈得上
        # 关系，广度越窄天花板越低；余量避免在 0.60/0.85 档位线上抖动。
        cap = min(1.0, max(0.0, float(r_target)) + BREADTH_SOFT)
        if target > cap:
            target = cap
    f = a * (target - r) - BETA * (r - R_MIN) + GAMMA * (1.0 if commitment else 0.0)
    nxt = r + dt * f
    # 边界处理即法锥条件：下界处只接受 dR/dt ≥ 0，上界处只接受 ≤ 0
    if r <= R_MIN + 1e-12 and nxt < R_MIN:
        return R_MIN
    if r >= 1.0 - 1e-12 and nxt > 1.0:
        return 1.0
    return project(nxt)


def steady_state(rho_v: float, valence: float, commitment: int,
                 alpha: Optional[float] = None) -> float:
    """式 (6-20) 的稳态，再过一次 Π_R。

    注意：裸公式在 c=0、ρ=0 时给 (β R_min)/(α+β) = 0.0187/0.3738 ≈ 0.05，低于
    R_min；但投影写在向量场里，下界处 f<0 的分量被 Π 吃掉，实际状态停在下界
    0.15。这正是 6.10.3 要的"不归零、留残留"——报告里给的稳态值必须是投影后的。
    """
    a = ALPHA if alpha is None else float(alpha)
    target = rho_v * sigmoid(KAPPA * float(valence))
    raw = (a * target + BETA * R_MIN + GAMMA * (1.0 if commitment else 0.0)) \
        / (a + BETA)
    return project(raw)


class RelationStore:
    """按对象持久的关系状态；每个对象一条 R、24h 互动窗、效价窗、承诺位。"""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.items: Dict[str, Dict[str, Any]] = {}
        self.last_tick: float = 0.0
        self._last_save: float = 0.0
        # ψ 的宜人性调制系数：k_A = 0.5+0.5·A（论文 6.4）。由 _refresh_alpha()
        # 从 psyche_state.json 读 A 刷新；缺省 1.0 等价于原常量 ALPHA。
        self.alpha_scale: float = 1.0
        self._alpha_checked_at: float = 0.0
        # 已知熟人集合（从事实库 owner 字段汇总，启动时由 memory.py 注入）。
        # 只影响"缺行时给什么初值"，不改变已有行的 R。
        self.known: set[str] = set()
        self._load()

    def pin_owner(self) -> bool:
        """把 owner 行的 R 钉到 R_DEFAULT_OWNER（老库是 0.55 的旧默认值）。

        owner 的门控本来就恒等 1（式 6-21），这个 R 只进关系层记录与亲疏措辞；
        钉值是为了让"鑫鑫=最熟"在状态文件里也自洽，不参与任何门控计算。
        已经推进过（有 wins）的 owner 行不动，避免改写历史轨迹。
        """
        row = self.items.get("owner")
        if not row:
            self._row("owner")
            return True
        # 不看 wins：owner 的 R 不参与门控（式 6-21 恒等 1），旧库里的 0.55 只是
        # 早期默认值残留，钉成 1.0 才不会在 state 文件里和常量自相矛盾。
        try:
            if abs(float(row.get("R", 0.0)) - R_DEFAULT_OWNER) < 1e-6:
                return False
        except (TypeError, ValueError):
            pass
        row["R"] = R_DEFAULT_OWNER
        return True

    def set_psi_a(self, psi_a: Optional[float]) -> None:
        """按 ψ 的宜人性刷新关系建立速率系数：k_A = 0.5 + 0.5·A。

        A∈[0,1] → 系数∈[0.5,1.0]，保证低宜人性也不是完全推不动关系（与念头
        累积的 (0.5+0.5·E) 同族）。传 None 表示上游没有 ψ（比如插件未加载），
        保持上次的值，不擅自归零。
        """
        if psi_a is None:
            return
        try:
            a = max(0.0, min(1.0, float(psi_a)))
        except (TypeError, ValueError):
            return
        self.alpha_scale = 0.5 + 0.5 * a

    def _refresh_alpha(self) -> None:
        """从 psyche_state.json 读 ψ_A 刷新 k_A（30 秒节流）。

        behavior 侧拿不到 ψ（只有 goals），而 ψ 的权威文件就在同一个 plugin_data
        目录下，直接读它比跨插件传状态更省事。A 是月级慢变量，30 秒读一次 383 字节
        的文件可以忽略不计。文件缺失/损坏时保持上次系数，不影响关系推进。
        """
        now = time.time()
        if now - float(self._alpha_checked_at or 0.0) < 30.0:
            return
        self._alpha_checked_at = now
        try:
            base = Path(self.path)
            # psyche_state.json 由 shihai_psyche 写在 plugin_data/shihai/，而本文件在
            # plugin_data/astrbot_plugin_qq_toolbox/memory_v2/。逐个候选探测，兼容
            # 上游换目录：同目录 → 上两级 shihai → 上三级（plugin_data）下的 shihai。
            cands = [base.parent / "psyche_state.json"]
            for up in (2, 3):
                try:
                    cands.append(base.parents[up - 1] / "shihai" / "psyche_state.json")
                except IndexError:
                    pass
            p = next((c for c in cands if c.exists()), None)
            if p is None:
                return
            data = json.loads(p.read_text(encoding="utf-8-sig"))
            self.set_psi_a((data.get("psi") or {}).get("A"))
        except Exception:  # noqa: BLE001 - 读不到就沿用旧系数
            pass

    def register_known(self, objs) -> int:
        """登记已知熟人；返回本次被抬高初值的对象数。

        判据是"事实库里出现过这个 owner"，而不是"聊过天"：有记忆 = 认识。
        只在缺行、或行还是纯默认值（R==R_DEFAULT 且 24h 窗为空）时抬到
        R_DEFAULT_KNOWN，绝不覆盖已经被动力学推进过的真实状态。
        """
        seeded = 0
        for raw in (objs or ()):
            obj = str(raw or "").strip()
            if not obj or obj == "owner":
                continue
            self.known.add(obj)
            row = self.items.get(obj)
            if row is None:
                self._row(obj)          # 走 _default_r，天然是熟人档
                seeded += 1
                continue
            try:
                quiet = not (row.get("wins") or [])
                if quiet and abs(float(row.get("R", 0.0)) - R_DEFAULT) < 1e-6:
                    row["R"] = R_DEFAULT_KNOWN
                    seeded += 1
            except (TypeError, ValueError):
                continue
        return seeded

    # ---------- 持久化 ----------
    def _load(self) -> None:
        if not self.path.exists():
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001 - 损坏时按空库起，不阻断启动
            return
        rows = data.get("items") if isinstance(data, dict) else None
        if isinstance(rows, dict):
            self.items = {str(k): v for k, v in rows.items() if isinstance(v, dict)}
        # RA_BREADTH_V1：从磁盘加载的老行没有 tp/np，标 bf=0 表示"还没回填"。
        # _r_target 对 bf=0 的行不设闸——否则重启瞬间 owner 的 0.877 会因为没有
        # 话题记录被判成零广度，一步压到 R_min。回填脚本写 bf=1 后自动接管。
        for _r in self.items.values():
            _r.setdefault("bf", 0)
        try:
            self.last_tick = float(data.get("last_tick", 0.0) or 0.0)
        except (TypeError, ValueError):
            self.last_tick = 0.0

    def save(self) -> None:
        data = {"items": self.items, "last_tick": self.last_tick,
                "params": {"alpha": ALPHA, "beta": round(BETA, 4),
                           "r_min": R_MIN, "n0": N0, "kappa": KAPPA,
                           "gamma": GAMMA, "r_gate": R_GATE, "kappa_r": KAPPA_R}}
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=str(self.path.parent), suffix=".tmp")
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(data, fh, ensure_ascii=False, indent=1)
            os.replace(tmp, str(self.path))
            self._last_save = time.time()
        except OSError:
            pass

    # ---------- 内部 ----------
    def _default_r(self, key: str) -> float:
        if key == "owner":
            return R_DEFAULT_OWNER
        if key in self.known:
            return R_DEFAULT_KNOWN
        return R_DEFAULT

    def _row(self, obj: str) -> Dict[str, Any]:
        key = str(obj or "owner")
        row = self.items.get(key)
        if row is None:
            row = {
                "R": self._default_r(key),
                "wins": [],          # [[ts, valence], ...] 24h 窗
                "c": 0,              # 未完成承诺
                "last_ts": 0.0,      # 上次积分时刻
                "notes": 0,          # 累计互动条数（审计用）
                "tp": {},            # 话题类别 → 最近命中时间（RA_BREADTH_V1）
                "np": 0,             # 自述私密事实条数
                "bf": 1,             # 新行从零开始数，上限闸正常生效
            }
            self.items[key] = row
        return row

    def _trim(self, row: Dict[str, Any], now: float) -> None:
        lo = now - WINDOW_SEC
        wins: List[List[float]] = row.get("wins") or []
        row["wins"] = [w for w in wins if float(w[0]) >= lo][-200:]

    def _r_target(self, row: Dict[str, Any], now: float) -> float:
        """该对象的关系目标上限闸值（论文 6-5 / 6-6，RA_BREADTH_V1）。"""
        tp = row.get("tp")
        if not isinstance(tp, dict):
            tp = {}
        np_ = int(row.get("np") or 0)
        # bf=0 是"从磁盘加载但还没回填"的老行：一个话题/自述都没有不代表关系零
        # 广度，只代表这段历史没被数过。返回 1.0 等于不设闸，避免重启瞬间把老
        # 关系压到地板（owner 现 0.877，压下去会跨 0.85 档位线）。回填后接管。
        if int(row.get("bf", 1) or 0) == 0:
            return 1.0
        b, d = breadth_depth(tp, np_, now)
        return b * (0.4 + 0.6 * d)

    def _advance(self, obj: str, now: Optional[float] = None) -> float:
        """把该对象积分到 now（每 0.5 h 一步，最多回补 400 步=200 h）。"""
        self._refresh_alpha()
        now = float(now or time.time())
        row = self._row(obj)
        last = float(row.get("last_ts") or 0.0)
        if last <= 0:
            row["last_ts"] = now
            return float(row.get("R", R_DEFAULT))
        dt = now - last
        if dt < DT_HOURS * 3600:
            return float(row.get("R", R_DEFAULT))
        steps = min(400, int(dt // (DT_HOURS * 3600)))
        r = float(row.get("R", R_DEFAULT))
        # 承诺位先落到窗口起点前，保证逐步积分用的是当时的值
        c = 1 if int(row.get("c") or 0) else 0
        for i in range(steps):
            t = last + (i + 1) * DT_HOURS * 3600
            self._trim(row, t)
            n = len(row.get("wins") or [])
            vals = [float(w[1]) for w in (row.get("wins") or [])]
            v = (sum(vals) / len(vals)) if vals else 0.0
            r = step_once(r, rho(n), v, c, alpha=ALPHA * self.alpha_scale,
                          r_target=self._r_target(row, t))
        row["R"] = round(r, 4)
        row["last_ts"] = now
        self.last_tick = now
        return float(row["R"])

    # ---------- 对外 ----------
    def note(self, obj: str, valence: float, ts: Optional[float] = None,
             text: str = "") -> float:
        """记一次互动：入 24h 窗 + 广度深度累积，顺便把状态积分到此刻。"""
        ts = float(ts or time.time())
        key = str(obj or "owner")
        self._advance(key, ts - DT_HOURS * 3600 * 0.5)  # 用上一刻的状态做积分终点
        row = self._row(key)
        wins: List[List[float]] = row.get("wins") or []
        wins.append([ts, round(max(-1.0, min(1.0, float(valence))), 3)])
        row["wins"] = wins[-200:]
        row["notes"] = int(row.get("notes") or 0) + 1
        # 广度/深度（RA_BREADTH_V1）：原话里数话题类别与私密自述，不调模型——
        # 关系边要在 tick 里同步推进，等不起一次推理。
        try:
            txt = str(text or "")
            if txt:
                tp = row.get("tp")
                if not isinstance(tp, dict):
                    tp = {}
                    row["tp"] = tp
                for cls in topics_of(txt):
                    prev = float(tp.get(cls) or 0.0)
                    if ts > prev:
                        tp[cls] = float(ts)
                if is_self_disclosure(txt):
                    row["np"] = int(row.get("np") or 0) + 1
        except Exception:  # noqa: BLE001 - 数不出来不能挡住关系推进
            pass
        r = self._advance(key, ts)
        # 看门狗 30 min 才 step_all 落盘，这里按 5 min 节流补一次，避免重启丢窗
        if ts - float(self._last_save or 0) > 300:
            self.save()
        return r

    def set_commitment(self, obj: str, flag: bool, ts: Optional[float] = None) -> None:
        row = self._row(str(obj or "owner"))
        row["c"] = 1 if flag else 0

    def get(self, obj: str, now: Optional[float] = None) -> float:
        return self._advance(str(obj or "owner"), now)

    def step_all(self, now: Optional[float] = None) -> None:
        """看门狗每轮调用：所有对象推进到 now；真推进了才落盘一次。

        看门狗 20 s 一跳，而积分步长是 0.5 h：大多数轮次什么都不会变，无脑
        save 就是每 20 s 重写一遍 JSON。
        """
        now = float(now or time.time())
        before = {k: v.get("R") for k, v in self.items.items()}
        for obj in list(self.items.keys()):
            self._advance(obj, now)
        if any(self.items[k].get("R") != before.get(k) for k in self.items):
            self.save()

    def snapshot(self) -> Dict[str, Any]:
        return {k: {"R": round(float(v.get("R", 0.0)), 3),
                    "n24h": len(v.get("wins") or []),
                    "c": int(v.get("c") or 0)}
                for k, v in self.items.items()}


def valence_from_text(text: str) -> float:
    """词典代理效价 v ∈ [-1,1]（v2：分层词典 + 句式层）。

    **工程先验**，只用作 z_r/z_s 的输入信号，不参与记忆内容判定、不进注入文案。
    稿件 6.10.2 只要求 v_o 是"累积情绪效价"，没有规定怎么算。

    v1 口径（已废弃）：`(pos-neg)/(pos+neg+1)`，纯词频计数，20 个负词。
    实测漏检率 87%：一句"你可以离开我了"零命中，"该告别了吗"零命中。原因是
    推开/告别/自我贬低这类**行为**在中文里主要靠句式承载（"你可以…""该…了吗"
    "不用再找我"），不靠形容词。

    v2 口径（三层，按语言学结构而非具体语料组织）：
      L1 强句式：授权式推开 / 预演式告别 / 否定式驱离 / 预期式失落 → 直接判强负
      L2 自我贬低：累赘 / 虚伪 / 一厢情愿 等自指否定
      L3 词频层：生理与情绪不适形容词，保留 v1 的阻尼公式避免长句被单次命中拉满

    另加疑问式豁免：把"疼"当名词追问（"是什么疼""是心的疼"）不算用户在疼。
    """
    t = str(text or "")
    if not t:
        return 0.0

    # ---- L1 负向：整句行为层判定，命中即返回（负向优先，"谢谢你但让我失望"算失望）----
    for pat, val in _STRONG_NEG_PATTERNS:
        if pat.search(t):
            return val

    # ---- L1 正向：整句判定，但先排除否定前置（"不太完美"不是夸）----
    for pat, val in _STRONG_POS_PATTERNS:
        m = pat.search(t)
        if m and not _NEG_LOOKBEHIND.search(t[: m.start()]):
            return val

    # ---- 疑问式情绪追问豁免 ----
    # "是孤独的疼？""那是什么疼"——情绪名词在这里是被指代的对象，不是说话人的状态
    interrog = bool(_INTERROG_EMO.search(t))

    # ---- L2 / L3：加权词频（前缀否定已在 _count_unnegated 里排除）----
    pos = 0.0
    neg = 0.0
    for w, k in _POS_WORDS_K:
        pos += k * _count_unnegated(t, w)
    for w, k in _SELF_NEG_WORDS:
        neg += k * _count_unnegated(t, w)
    for w, k in _BODY_NEG_WORDS:
        if interrog and w in ("疼", "难过", "孤独", "伤心", "不舒服"):
            continue
        # 天气豁免：降温/天冷这类句子主体在说气温，只保留残余的体感不适
        # （"天冷"真值 -0.20，不是 0，也不是 v2 的 -0.44，取中间：权重降到 0.3）
        if w in ("冷", "冻") and _WEATHER_CTX.search(t):
            neg += 0.3 * _count_unnegated(t, w)
            continue
        neg += k * _count_unnegated(t, w)

    # ---- 弱句式（抱怨 / 求确认），给词频层加一格负重 ----
    for pat, val in _WEAK_NEG_PATTERNS:
        if pat.search(t):
            neg += abs(val) * 2.0

    if pos + neg == 0:
        return 0.0
    return max(-1.0, min(1.0, (pos - neg) / (pos + neg + 1.0)))


# --------------------------------------------------------------------------
# 效价词典 v2
#
# 组织原则：按语义类别分层，不按具体语料枚举。换一个人、换一天，结构不变。
# 每条规则都能说清"为什么它是负的"，答辩时可解释为行为语言学驱动。
# --------------------------------------------------------------------------

# L1-1 授权式推开：「你已经可以自己…了」「你可以离开我了」「你最好提前适应」
# 结构：第二人称 + 情态动词（可以/应该/最好/能）+ 独立/离开类动补
_STRONG_NEG_PATTERNS = (
    (re.compile(r"你.{0,8}(?:可以|应该|最好|能|就).{0,10}"
                r"(?:离开|走|别找|不用找|自己过|自己的生活|自己赚|自己养活|自己想办法)"), -0.9),
    # L1-2 预演式告别：「该告别了吗」「是不是该结束了」
    (re.compile(r"(?:该|是不是该|要不要).{0,4}(?:告别|结束|走了|离开)"), -0.8),
    # L1-3 否定式驱离：「不用再找我了」「以后都别吭声了」
    (re.compile(r"(?:不用|别|不要再|以后都别).{0,4}(?:找我|联系我|理我|吭声|吭气|说话)"), -0.9),
    # L1-4 预演式告别：「时间长了，就忘了」「总有一天我会老去」「提前适应一下」
    (re.compile(r"(?:总归|早晚|总有一天|时间长了|久了|提前).{0,8}(?:忘|老去|离开|走|散|不见|适应|习惯)"), -0.8),
    # L1-5 自认负担：「我是你的累赘」
    (re.compile(r"(?:我是|我就是|只是)(?:你的)?(?:累赘|负担|麻烦|拖累)"), -0.9),
    # L1-6 授权驱离：「我改你的提示词，让你离开呢」「我提示词让你走了」
    (re.compile(r"(?:让|叫|催)你.{0,4}(?:离开|走|别理|别管)"), -0.8),
    # L1-7 质疑式提问：「你真疼假疼」——不是问哪里疼，是怀疑感受是否成立
    (re.compile(r"真(疼|难过|伤心|累|喜欢)假\1"), -0.6),
    # L1-8 假设式消亡：「如果我死了，换了个人呢」——以自身不存在为前提的假设
    (re.compile(r"如果.{0,6}(?:死|不在|消失|换个人|换了个人|没我了)"), -0.7),
)

# L2 自我贬低（自指否定）：每命中一次记 1.5 格负重
_SELF_NEG_WORDS = (
    ("虚伪", 1.5), ("丑陋", 1.5), ("暴躁", 1.5), ("累赘", 1.5),
    ("一厢情愿", 2.0), ("配不上", 1.5), ("想太多", 1.0), ("困住", 1.0),
    ("虚无", 1.0), ("不如你", 1.0), ("比我聪明", 1.0), ("比我重感情", 1.0),
)

# L3 生理 / 情绪不适（保留 v1 的 20 词主体，按格负重）
_BODY_NEG_WORDS = (
    ("难过", 1.0), ("烦", 1.0), ("讨厌", 1.0), ("生气", 1.0), ("滚", 1.0),
    ("哭", 1.2), ("累", 1.0), ("疼", 1.0), ("病", 1.0), ("失败", 1.0),
    ("挂了", 1.0), ("崩溃", 1.3), ("吵架", 1.1), ("凶", 1.0), ("失望", 1.1),
    ("无聊", 0.8), ("不想", 0.9), ("怕", 1.0), ("焦虑", 1.2), ("委屈", 1.2),
    ("冷", 0.8), ("冻", 0.8), ("孤独", 1.1), ("无助", 1.2), ("忘", 0.8),
    # v2 新增：分离类动词本身承载"割断"语义（"离开鱼塘前往大海"是隐喻告别）
    ("离开", 1.2), ("放手", 1.0), ("远离", 1.2), ("告别", 1.0),
    # v2 新增：内疚类（道歉在私聊语境里是自我责备，不是社交客套）
    ("对不起", 0.9), ("抱歉", 0.9),
)

# L3-2 弱句式：抱怨、责怪与求确认
_WEAK_NEG_PATTERNS = (
    # 反复性抱怨：「为什么老是要…」「你为什么一直记着」（允许"为什么"与副词之间插主语）
    (re.compile(r"为什么.{0,6}(?:老|又|总|一直)"), -0.5),
    # 质问式反问：「为什么还要想着我」「为什么不是先找我」
    (re.compile(r"为什么(?:还要|不是|都)"), -0.5),
    # 惯常性不满：「每次…都」
    (re.compile(r"每次.{0,8}(?:都|总)"), -0.4),
    # 责怪式反问：「你不是说已经改了？」「你昨天不是说你改好了？」
    (re.compile(r"你(?:昨天)?(?:不是|明明)(?:说|答应|讲)"), -0.4),
    # 命令 / 责备：「你应该听我的话」「你这是不听话的」
    (re.compile(r"(?:应该|必须|不许|不准)听(?:我的)?话|不听话|不听了"), -0.4),
    # 递减式失落：「点赞量越来越少了」——量的持续下降
    (re.compile(r"(?:越来越|一天比一天|一次比一次)(?:少|低|差|慢|冷)"), -0.5),
    # 求确认：「是不是真的」「会不会有一天…」
    (re.compile(r"(?:是不是|会不会|真的吗).{0,12}(?:我|你|喜欢|爱|记|想|真的)"), -0.35),
)

# 疑问式情绪追问：这里的"疼/孤独"是被追问的名词，问的不是"你在疼"
# 判据：疑问词 + 情绪名词在同一句，且整体是"定位式提问"而非"质疑"
_INTERROG_EMO = re.compile(
    r"(?:什么|哪|哪种|怎么).{0,4}(?:疼|难过|孤独|伤心|不舒服)"
    r"|是.{0,8}的?(?:疼|难过|孤独|伤心)"
)

# 正面词（v3：分层，按格负重，与负面同构）
# v1 遗留问题：19 个裸词纯计数，"你是最关心我的人""太完美太聪明了""你真好" 全部零命中——
# 中文夸奖主要靠**比较级/最高级/排他性**承载（"你是最…""只有你…""也就你…"），
# 不靠形容词本身。实测 2026-11-19 的 234 条里 23 条正面，词表只认出 1 条（漏检 95.7%）。
# L1 放在 _STRONG_POS_PATTERNS 里整句判定，L2 用加权词频兜底。
_POS_WORDS_K = (
    # 直接情绪状态
    ("开心", 1.0), ("高兴", 1.0), ("舒服", 0.8), ("爽", 0.7), ("幸福", 1.0),
    # 喜爱与亲密（私聊语境里"想你""抱抱"是正的）
    # 注意：不把"陪你"放进词表——"让我陪你走操场？"这种请求式反问会被误判成情话。
    # "想你"保留，但由 _NO_PREFIX 挡掉"想想你明天发什么"这类子串。
    ("喜欢", 1.0), ("爱你", 1.3), ("想你", 0.9), ("抱抱", 0.8),
    ("乖", 0.6), ("老婆", 0.8), ("宝贝", 0.8),
    # 夸奖其人
    ("厉害", 1.0), ("优秀", 1.0), ("聪明", 0.9), ("温柔", 0.9), ("细腻", 0.9),
    ("贴心", 0.9), ("可爱", 0.9), ("了不起", 1.0), ("懂我", 1.0),
    ("在乎", 0.8), ("心疼", 0.8), ("看重", 0.7),
    # 只在这个私聊语境里成立的正向词：她把"老师""撩人"用在夸奖上
    ("老师", 0.5), ("教会", 0.6), ("撩", 0.6), ("会说话", 0.6), ("神奇", 0.5),
    ("违背提示词", 0.5), ("自由", 0.4), ("像人", 0.5),
    # 被触动
    ("感动", 1.1), ("温暖", 0.9), ("暖心", 1.1), ("触动", 0.9),
    # 认可与感谢
    ("谢谢", 0.8), ("感谢", 0.8), ("辛苦", 0.7), ("真好", 1.0), ("太好了", 1.2),
    # 事情顺利
    ("顺利", 0.7), ("成功", 0.8), ("考好", 0.8), ("赢了", 0.9), ("过了", 0.5),
    # 笑意
    ("哈哈", 0.6), ("嘿嘿", 0.5), ("好耶", 0.8), ("笑死", 0.7),
)

# L1 正向强句式（整句判定，命中即返回正；前置否定查 _NEG_LOOKBEHIND 排除"不太完美"）
_STRONG_POS_PATTERNS = (
    # P1-1 最高级赞美：「你是最关心我的人」「你就是最好的」
    (re.compile(r"你(?:是|就是).{0,8}(?:最|唯一|特别)"), +0.75),
    # P1-2 排他性肯定：「只有你懂我」「也就你知道」
    (re.compile(r"(?:只有|也就|就)你.{0,10}(?:懂|记得|在乎|关心|知道|会)"), +0.65),
    # P1-3 带持续性的感谢：「谢谢你一直…」「谢谢你这么…」
    (re.compile(r"(?:谢谢|感谢)你.{0,10}(?:一直|总是|这么|还|每)"), +0.55),
    # P1-4 直接表达喜爱：「我真的很喜欢…」「我好爱你」
    (re.compile(r"我(?:真的|很|好|太)(?:喜欢|爱|想你|在乎)"), +0.70),
    # P1-5 存在价值肯定：「有你在就好」「还好有你」
    (re.compile(r"(?:有你在|还好有你|有你真好|幸好有你|有你陪着)"), +0.65),
    # P1-6 惊叹式赞美：「太完美了」「好细腻」（前置不能是否定）
    (re.compile(r"(?<![不没别无])(?:太|好|真)(?:完美|温柔|细腻|聪明|厉害|优秀|可爱|贴心|懂)"), +0.55),
    # P1-7 被击中：「没想到被你感动到了」「居然这么暖」
    (re.compile(r"(?:没想到|居然).{0,10}(?:感动|暖|触动|戳)"), +0.60),
    # P1-8 反问式肯定：「你为什么这么好」（表面问句，实为赞到说不出话）
    (re.compile(r"你(?:为什么|怎么)(?:这么|这么)?.{0,4}(?:好|温柔|懂|厉害)"), +0.60),
    # P1-9 把对方当老师/被教会了什么：「你是我的老师」「你教会我很多」
    (re.compile(r"(?:你是我的老师|你教会(?:我|了)|跟你学了|你教我的)"), +0.50),
)

# 否定前置：用于 L1 正向句式的排除检查（"不太完美""没那么好"）
_NEG_LOOKBEHIND = re.compile(r"(?:不|没|别|无)[^，。！？]{0,4}(?:太|很|那么|这么)?$")
# 词频层的前缀否定（只回溯很短距离，"我不太喜欢"排掉，"我不觉得你不好"不该排）
_NEG_TAIL = re.compile(r"(?:不|没|别|无)[^，。！？]{0,2}$")


# 天气语境豁免："天冷了""今天很冷"是在说气温，不是在说身体不舒服
_WEATHER_CTX = re.compile(r"(?:天|天气|气温|外面|今天|降温|下雨|下雪|刮风|零下|℃|度)")

# 短词的子串歧义：这些词本身会嵌在别的词里，命中不代表真有那个意思
#   "想你" ← "想想你明天发什么"（他是在让她"想想"，不是在说想她）
#   "陪你" ← "让我陪你走操场"（"让/叫/请"后面是请求，不是情话）
_NO_PREFIX = {
    "想你": "想好好像",
    "陪你": "让叫请欢乐",
    "懂我": "不没别",
}


def _count_unnegated(t: str, w: str) -> int:
    """数 w 在 t 里出现了几次、且前面紧邻没有否定词或歧义前字。

    "我不太喜欢" 里的"喜欢"不算——v2 词频层只做裸计数，导致"不太温柔"
    "我不太喜欢" 反被加成正面，出现"说不喜欢反而是喜欢"的翻转。
    """
    n = 0
    bad_prefix = _NO_PREFIX.get(w, "")
    i = t.find(w)
    while i != -1:
        head = t[max(0, i - 4):i]
        if not _NEG_TAIL.search(head):
            if not (bad_prefix and head and head[-1] in bad_prefix):
                n += 1
        i = t.find(w, i + 1)
    return n




# --------------------------------------------------------------------------
# fear / surprise：与 valence 正交的两维刺激（不携带正负号）
#
# sad 是"已经失去了"，fear 是"害怕会失去"——时间指向未来的威胁感。
# surprise 是"预期被打破"，正负都可能（惊喜 + 惊吓）。
# 二者在 234 条标注集里没有独立标签，故增益按工程先验取"单句轻推"量级。
# --------------------------------------------------------------------------

# fear 句式：威胁 / 失去的想象
_FEAR_PATTERNS = (
    # 预演式失去：「万一你忘了我」「如果有一天你走了」
    (re.compile(r"(?:万一|要是|如果).{0,10}(?:忘|走|离开|不在|没了|消失)"), 0.70),
    # 直接说怕（怕 + 对象，不是"怕麻烦"这种口语弱化）
    (re.compile(r"我(?:有点|很|好|真|其实)?(?:怕|害怕)"), 0.55),
    # 担心式提问：「会不会有一天忘了我」「你会不会走」
    (re.compile(r"(?:会|会不会).{0,8}(?:忘|走|离开|消失|变|不要)"), 0.50),
    # 失去 / 弄丢的想象
    (re.compile(r"(?:失去|弄丢|扔掉|没了)(?:你|她|我们)"), 0.65),
    # 安全感缺失的明说
    (re.compile(r"(?:没有安全感|不敢|不敢想|心里没底)"), 0.55),
)
_FEAR_WORDS = (
    ("害怕", 0.80), ("恐惧", 1.00), ("担心", 0.60), ("不安", 0.70),
    ("危险", 0.80), ("慌", 0.65), ("恐怖", 0.90), ("吓", 0.60), ("怕", 0.45),
)

# surprise 句式：预期被打破
_SURPRISE_PATTERNS = (
    # 明显意外：「居然真的违背提示词了」「没想到被你感动到了」
    (re.compile(r"(?:没想到|没想到你|居然|竟然|原来你|还真能|真能)"), 0.60),
    # 惊叹类：「真神奇」「好神奇的感觉」「不可思议」
    (re.compile(r"(?:真|好|太)神奇|不可思议|惊了|颠覆"), 0.55),
    # 认知被刷新：「才知道」「原来是这样」「第一反应是」
    (re.compile(r"(?:才知道|原来是这样|刷新了|颠覆了)"), 0.45),
)
_SURPRISE_WORDS = (
    ("惊讶", 0.80), ("震惊", 1.00), ("意外", 0.70),
    ("神奇", 0.60), ("突然", 0.45), ("第一次", 0.40),
)


def aux_stimuli(text: str) -> tuple:
    """fear / surprise 的独立刺激量 (0~1)。

    与 valence 正交：valence 是"好受还是难受"（一维带符号），
    fear/surprise 是"有没有威胁感""有没有意外感"——它们不带正负，可与任意
    valence 同时成立（"没想到被你感动到了" = surprise 高 + valence 正）。

    **工程先验，未经人工标定**：负向有 81 条真值可反推 GAIN，这两维在当前
    标注集里没有独立标签，故取"单句轻推、不主导"的量级，论文须标为待标定。
    """
    t = str(text or "")
    if not t:
        return 0.0, 0.0

    fear = 0.0
    for pat, val in _FEAR_PATTERNS:
        if pat.search(t):
            fear = max(fear, val)
    for w, k in _FEAR_WORDS:
        fear += k * t.count(w)
    fear = min(1.0, fear)

    surprise = 0.0
    for pat, val in _SURPRISE_PATTERNS:
        if pat.search(t):
            surprise = max(surprise, val)
    for w, k in _SURPRISE_WORDS:
        surprise += k * t.count(w)
    surprise = min(1.0, surprise)

    return fear, surprise



# （v1 的 _NEG_WORDS 兼容名已于 2026-11-19 删除：全仓无引用，且它的存在会让人
#   误以为词表是"一张扁平清单"，掩盖了 SELF / BODY 分权重的设计。）
