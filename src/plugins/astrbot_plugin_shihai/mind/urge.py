"""念头引擎。

    du/dt = interest(e, a) × timing_fit(t) × mood_state(e)

物理含义：念头不是定时器，是一个可积累的量——越在意的人攒得越快，
刚聊过清零，被冷落门槛自动抬高（STREAK_GATE_STEP）。

参数：
    FIRE_THRESHOLD  2.10        念头攒到此值才主动开口
    URGE_CEILING    3.0         念头上限
    STREAK_GATE_STEP 0.2        被冷落一次门槛 +0.2
    RHYTHM_ON/OFF   1.45 / 0.48 作息命中/不命中时段的增速
    INTEREST_FLOOR  0.30        情绪退潮后的在意下限，保证念头仍在积累

自适应阈值带硬饱和上限 3.5，防止极端负反馈下永久沉默。

量纲归属（重要）：
    u 不是选型分 U（U = Q + β·Σg·φ + bonus + 扰动，见 behavior/policy.py）。
    u ∈ [0, URGE_CEILING]，只回答"这一轮要不要开口"；U 回答"开口做什么"。
    两者唯一的连接是一个二值门：u 越过有效阈值（fire_threshold + streak_gate）
    之后，engine 才产出 fire_pending 候选，行为层这才开始用 U 给候选打分。
    因此"u 从 2.0 退到 1.4"的含义是"本轮不越阈、不产出候选"，
    不是"在候选里排到第二名"——两个量纲不可互相比较。冷战分支
    （负性主导时 u - 0.15·dt_hours）作用的正是这个门，表现为"这几轮她不主动出声"，
    而不是"她选了别的出口"。
"""

from __future__ import annotations

from typing import Dict, Optional

from .state import clamp


class UrgeEngine:
    """u(t) 积分器。调用方每 tick 调一次 step，隔天用 should_fire 判断开口。
"""

    def __init__(
        self,
        base_rate: float = 0.55,
        rhythm_on: float = 1.45,
        rhythm_off: float = 0.48,
        quiet_start: int = 1,
        quiet_end: int = 8,
        urge_ceiling: float = 3.0,
        urge_floor: float = 0.8,
        interest_floor: float = 0.30,
        active_hours: tuple[int, int] = (8, 24),
        psi_ref: Optional[Dict[str, float]] = None,
    ):
        self.base_rate = clamp(float(base_rate), 0.0, 3.0)
        self.rhythm_on = clamp(float(rhythm_on), 0.0, 3.0)
        self.rhythm_off = clamp(float(rhythm_off), 0.0, 3.0)
        self.quiet_start = int(clamp(float(quiet_start), 0, 23))
        self.quiet_end = int(clamp(float(quiet_end), 0, 23))
        self.urge_ceiling = clamp(float(urge_ceiling), 1.0, 10.0)


        # 现在冷战只压增速、并留一个 floor，情绪退潮后 u 能直接从这里续上。
        self.urge_floor = clamp(float(urge_floor), 0.0, self.urge_ceiling)

        # love≈3e-5、happy≈1e-3，记忆激活 recent_max_a 也为 0，
        # interest = 0.5·(love+happy) + 0.5·recent_max_a ≈ 0.0003，

        # fire_eval 连续三天 47/48/条全是 under —— 主动出口整体停摆，
        # 抖音、唱歌这些「被选中的出口」自然一次都轮不到。
        # 平静 ≠ 不想说话：在意程度要有下限，u 在没人理的时候仍能慢慢攒。
        # 0.30 → 白天空转约 0.19/h，一次成功开口归零后约 9 小时够到阈值，
        # 一天两三次主动的量级；情绪和记忆激活在此基础上往上加成。
        self.interest_floor = clamp(float(interest_floor), 0.0, 0.9)
        self.active_hours = active_hours
        self.psi_ref = psi_ref if psi_ref is not None else {}

    # ---------- 三个因子 ----------

    def interest(self, e: Dict[str, float], recent_max_a: float) -> float:
        """兴趣度 [0,1]：情绪（love/happy）与激活记忆，叠加一个在意下限。

    下限见 __init__ 里的 interest_floor 说明：情绪退潮后不能把「想不想说话」
    一起归零，否则一整天不刺激 → 念头永不增长 → 主动行为全消失。

"""
        warm = 0.5 * (float(e.get("love", 0.0)) + float(e.get("happy", 0.0)))
        base = 0.5 * warm + 0.5 * clamp(recent_max_a, 0.0, 1.0)
        return clamp(self.interest_floor + (1.0 - self.interest_floor) * base, 0.0, 1.0)

    def timing_fit(self, hour: int) -> float:
        """时间适配度：安静时段 0（绝不打扰），作息命中 RHYTHM_ON，其余 RHYTHM_OFF。
"""
        h = int(hour) % 24
        if self.quiet_start <= h < self.quiet_end or (
            self.quiet_start > self.quiet_end
            and (h >= self.quiet_start or h < self.quiet_end)
        ):
            return 0.0
        if self.active_hours[0] <= h < self.active_hours[1]:
            return self.rhythm_on
        return self.rhythm_off

    def mood_state(self, e: Dict[str, float]) -> float:
        """情绪状态因子：低落时念头发散慢，积极时发散快。钳位 [0.2, 1.5]。
"""
        positive = float(e.get("love", 0.0)) + float(e.get("happy", 0.0))
        negative = (float(e.get("sad", 0.0)) + float(e.get("angry", 0.0))
                    + float(e.get("fear", 0.0)))
        return clamp(1.0 + 0.5 * positive - 0.6 * negative, 0.2, 1.5)

    # ---------- 积分 ----------

    def step(
        self,
        u: float,
        e: Dict[str, float],
        recent_max_a: float,
        hour: int,
        dt_hours: float,
        suppressed: bool = False,
    ) -> float:
        """推进 du/dt 一个 tick。suppressed=True（"别老找我"生效期）时 u 只降不涨。
"""
        if suppressed:
            return clamp(u - 0.1 * dt_hours, 0.0, self.urge_ceiling)
        # 冷战：负性情绪压过正向时她没心情多说话。与 suppressed 的区别在于由头——
        # 那个是"对方让我别老找他"，这个是"我自己不高兴"。

        # 不是 0-1 的直觉值。

        # 实操上会死锁——一旦 u 被减到 0，情绪再好也要从头攒满一整程。

        # 行为语义没变（不振作的时候开口意愿明显更低），只是不再归零。
        pos = float(e.get("love", 0.0)) + float(e.get("happy", 0.0))
        neg = (float(e.get("sad", 0.0)) + float(e.get("angry", 0.0))
               + float(e.get("fear", 0.0)))
        if neg >= 0.02 and neg > pos:
            fit = self.timing_fit(hour)
            if fit <= 0.0:
                return clamp(max(u, self.urge_floor), 0.0, self.urge_ceiling)
            e_scale = clamp(float(self.psi_ref.get("E", 0.6)), 0.0, 1.0)
            base = self.base_rate * (0.5 + 0.5 * e_scale) * 0.5
            du = base * self.interest(e, recent_max_a) * fit * self.mood_state(e) * dt_hours
            u0 = max(u, self.urge_floor)
            return clamp(u0 + du, 0.0, self.urge_ceiling)
        fit = self.timing_fit(hour)
        if fit <= 0.0:
            return u  # 安静时段冻结（不清零，醒来接着攒）
        # E 以 (0.5+0.5·E) 缩放 u 的累积速率，不是发送概率。
        # 写成 p_initiate = p0·E 是错的：E 若按 1–5 分代入会得出大于 1 的概率
        e_scale = clamp(float(self.psi_ref.get("E", 0.6)), 0.0, 1.0)
        base = self.base_rate * (0.5 + 0.5 * e_scale)
        du = base * self.interest(e, recent_max_a) * fit * self.mood_state(e) * dt_hours
        return clamp(u + du, 0.0, self.urge_ceiling)

    def should_fire(self, u: float, fire_threshold: float, streak_gate: float,
                    threshold_max: float = 3.5) -> bool:
        """u ≥ 有效阈值即开口。有效阈值 = 基准 + 冷落累计，硬饱和 threshold_max。
"""
        eff = min(float(fire_threshold) + float(streak_gate), float(threshold_max))
        return u >= eff

    # ---------- 由头锚点 ----------

    ANCHOR_HINTS = {
        "revisit": "想起一件以前的事（回访旧事），自然地跟鑫鑫提起，像顺手想起一样",
        "promise": "之前聊过一件没下文的事（承诺跟进），关心一句后来怎么样了",
        "recent": "有一阵没跟鑫鑫说话了（关心近况），自然地打个招呼问一句在忙什么",
    }

    @staticmethod
    def anchor_hint(kind: str) -> str:
        return UrgeEngine.ANCHOR_HINTS.get(kind, "找个自然的理由说句话")
