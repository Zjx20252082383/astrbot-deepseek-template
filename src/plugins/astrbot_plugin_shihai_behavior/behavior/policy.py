"""策略选择引擎（论文 §5.9 策略选择方程 + 整合稿 §17.4 内生探索）。

    b* = argmax_b [ (1 − ε)·U(b) + ε·n(b) ]                        (17-3)
    ε(g_relation) = ε_max / [1 + exp(k·(g_relation − g₀))]         (17-4)

U(b) = Q + β·Σ g_i·φ_i（§5.9 策略打分，来自 L_adapt 的 q_table 与 behaviors.json 的 phi）；
n(b) 为动作新颖性权重（§17.4 表 17-3：绘画0.80/哼唱0.60/检索0.50/记忆整理0.40/
反思日记0.30/对话回复0.10，behaviors.json 每行为配 novelty）；
ε 为探索系数：g_relation 高（互动频繁）→ ε→0 优先维持关系；
g_relation 低（长期沉默）→ ε 升至 0.30 以上 → 自发探索，避免完全沉默。
默认 ε_max=0.35、g₀=0.5、k=6（工程先验，§17.6 未验证项：最优标定留待用户对照实验）。
"""

from __future__ import annotations

import math
import random
from typing import Any, Dict, List, Optional, Set, Tuple

from .actions import check_requires


class PolicyEngine:
    def __init__(self, beta: float = 0.8,
                 explore_enabled: bool = True,
                 epsilon_max: float = 0.35,
                 epsilon_g0: float = 0.5,
                 epsilon_k: float = 6.0):
        self.beta = max(0.0, min(3.0, float(beta)))
        self.explore_enabled = bool(explore_enabled)
        self.epsilon_max = max(0.0, min(1.0, float(epsilon_max)))
        self.epsilon_g0 = max(0.0, min(1.0, float(epsilon_g0)))
        self.epsilon_k = max(0.1, float(epsilon_k))
        # 只读旁路：select 每轮把打分构成写在这里，供日志与事后归因读取。
        # 不参与任何判定，删掉这个属性不影响选型结果。
        self.last_debug: Dict[str, Any] = {}

    def explore_epsilon(self, g_relation: float) -> float:
        """式 17-4：探索系数由关系维护目标驱动。"""
        if not self.explore_enabled:
            return 0.0
        return self.epsilon_max / (
            1.0 + math.exp(self.epsilon_k * (float(g_relation) - self.epsilon_g0)))

    def goal_term(self, state: Dict[str, Any], action: Dict[str, Any]) -> float:
        """Σ g_i·φ_i：目标权重与行为权重的内积，行为间的天然差距全部来自这里。"""
        g = state.get("goals", {}) or {}
        return sum(float(g.get(gid, 0.0)) * float(w)
                   for gid, w in (action.get("phi") or {}).items())

    def score(self, state: Dict[str, Any], action: Dict[str, Any],
              epsilon: float = 0.0,
              goal_override: Optional[float] = None,
              q_scale: float = 1.0) -> float:
        """单行为打分：U = context_score × (1 + α·Q_norm)；加探索项 (1−ε)·U + ε·n。

        乘性解耦（§6）：语境分（g·φ）是主驱动，Q 是微调。
        Q 归一化到 0-1 后乘性微调，最多 +50%，不会碾压新语境。
        解决"Q 表越滚越大最后垄断"的问题。

        goal_override：冷启动热身期传入被收缩过的 Σg·φ（见 select 的 phi_warm）。
        q_scale：冷启动热身期对 Q 的缩放。只收 phi 不收 Q，实测会让 Q 变成
        唯一的区分因素——重启首轮 Q 最高的出口独占 77%，正是要避免的那种垄断。
        """
        q = float((state.get("q_table", {}) or {}).get(action.get("id", ""), 0.0))
        q = q * float(q_scale)
        # Q 归一化：Q 的实际量级被 adapt 压在 ±0.2（上界 0.35 的旧值已迁移），
        # 原来按 /2 归一化，再乘 α=0.5，Q 最多只值 +5% —— 那点杠杆被 0.35 的
        # 随机噪声直接盖住，"被夸的出口更容易再出场"这条学习等于没接。
        # 改成按 ±0.4 归一化、α=0.9：好坏最多各影响 ±45%，仍是微调，不再隐形。
        q_norm = min(1.0, max(-1.0, q / 0.4))
        gt = (self.goal_term(state, action)
              if goal_override is None else float(goal_override))
        # 乘性解耦：U = context_score × (1 + α·Q_norm)
        alpha = 0.9
        context_score = self.beta * gt
        u = max(0.0, context_score * (1.0 + alpha * q_norm))
        novelty = float(action.get("novelty", 0.1))
        return (1.0 - epsilon) * u + epsilon * novelty

    def select(
        self, state: Dict[str, Any], behaviors: List[Dict[str, Any]],
        anchor_kinds: List[str],
        available_needs: Optional[Set[str]] = None,
        bonus: Optional[Dict[str, float]] = None,
        ignore_anchor: bool = False,
        phi_warm: float = 1.0,
    ) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]], float]:
        """从涌现候选中选一个行为。

        候选条件：enabled + proactive + 锚点匹配 + requires 满足 + 适配器可用。
        available_needs：本次运行真正可用的出口（qzone/draw/ai_cover）。
        未传时按"没有适配器"处理，避免把不可执行的行为选中后空转。

        bonus：冷落加成。Q 表是正反馈——被回应过的出口越赢越赢，最后垄断
        （实测 10 天里承诺跟进占 67%，五条行为一次没露面）。bonus 给长期没
        出场的出口一点补偿，让打分重新有机会竞争。
        ignore_anchor：锚点放宽（仅在严格候选池为空时用，避免锁死）。
        phi_warm：冷启动热身系数 0→1。进程刚起来时 Σg·φ 向均值收缩、Q 同时
        缩放，之后线性放开——重启瞬间不该让权重表最高或历史分最高的出口
        通吃第一轮，那是"谁天生占优"，不是"此刻想做什么"。1.0 即不热身。
        """
        best: Optional[Tuple[float, Dict[str, Any], Dict[str, Any]]] = None
        rows: list = []  # 旁路：每个候选的打分构成（不含随机项），供归因
        eps = self.explore_epsilon(float(
            (state.get("goals", {}) or {}).get("g_relation", 0.5)))
        bo = bonus or {}
        mean_gt: Optional[float] = None
        if phi_warm < 1.0:
            ts_gt = [self.goal_term(state, a) for a in behaviors
                     if a.get("enabled", True) and a.get("proactive")]
            if ts_gt:
                mean_gt = sum(ts_gt) / len(ts_gt)
        for act in behaviors:
            if not act.get("enabled", True) or not act.get("proactive"):
                continue
            need = str(act.get("needs") or "").strip()
            if need and (available_needs is None or need not in available_needs):
                continue  # 需要的出口此刻不可用（服务没起/没拿到 bot/没有 key）
            anchors = act.get("anchor") or ["recent"]
            matched = next((a for a in anchor_kinds if a in anchors), None)
            if matched is None:
                if not ignore_anchor:
                    continue
                matched = anchor_kinds[0] if anchor_kinds else "will"
            if not check_requires(act, state):
                continue
            # 扰动 0.35：phi 加权后各行为的天然差距只有 0.3 左右，0.05 的随机
            # 等于没有随机——实测会让某一个出口 100% 通吃。放大到与差距同量级，
            # 让分数接近的行为轮换出场，而不是永远同一个。
            gt = None
            if mean_gt is not None:
                gt = mean_gt + (self.goal_term(state, act) - mean_gt) * phi_warm
            aid = str(act.get("id", ""))
            gt_eff = self.goal_term(state, act) if gt is None else gt
            base = self.score(state, act, eps, goal_override=gt, q_scale=phi_warm)
            bon = float(bo.get(aid, 0.0))
            noise = random.random() * 0.35
            s = base + bon + noise
            # ctx_term / q_term 分开记：重启后若某一出口通吃，能一眼看出是
            # "权重项没热身开"还是"Q 又爬回来了"，不用回头翻代码。
            rows.append({
                "action": aid,
                "U_final": round(s, 4),
                "U_pre": round(base + bon, 4),
                "ctx_term": round(self.beta * gt_eff, 4),
                "q_term": round(float(
                    (state.get("q_table", {}) or {}).get(aid, 0.0)) * phi_warm, 4),
                "bonus": round(bon, 4),
                "noise": round(noise, 4),
            })
            if best is None or s > best[0]:
                anchor = next((a for a in (state.get("fire_pending", {})
                                           or {}).get("anchors", [])
                               if a.get("kind") == matched), {})
                best = (s, act, anchor or {"kind": matched, "node": "", "content": ""})
        if best is None:
            # 静默动作化（§5）：把"不开口"从被动结果变成主动决策。
            # 当所有候选动作的预期效用都极低时，显式选择 silence，
            # 而不是返回 None 让上层猜"是没选到还是不想说"。
            # silence 的效用 = 0.2（基础分）+ 时间因子（深夜更高）+ 频率因子（刚说过话更高）
            silence_score = 0.2
            # 时间因子：晚上 23:00-7:00 更倾向于沉默
            import datetime
            hour = datetime.datetime.now().hour
            if hour >= 23 or hour < 7:
                silence_score += 0.15
            # 频率因子：刚说过话（最近 30 秒内有发言）更倾向于沉默
            last_speak_ts = state.get("last_speak_ts", 0)
            import time as _time
            if last_speak_ts and _time.time() - last_speak_ts < 30:
                silence_score += 0.1
            silence_action = {
                "id": "silence",
                "label": "保持安静",
                "category": "silence",
                "proactive": True,
                "needs": "",
                "novelty": 0.0,  # 沉默不是新鲜事
                "phi": {},
            }
            silence_anchor = {"kind": "silence", "node": "", "content": ""}
            self.last_debug = {"phi_warm_at_select": round(phi_warm, 4),
                               "q_scale_at_select": round(phi_warm, 4),
                               "eps": round(eps, 4), "tie_top": 0,
                               "candidates": [],
                               "selected": "silence",
                               "silence_score": round(silence_score, 4)}
            return silence_action, silence_anchor, silence_score
        # 并列诊断：U_pre（不含随机项）的最大值有几个候选同时取到。并列多说明
        # 扰动幅度不够、不是 tie-break 的错；tie-break 本身是"先遍历先赢"，
        # 即 behaviors.json 的顺序，属于结构性偏好，需要靠观测发现。
        top_pre = max(r["U_pre"] for r in rows) if rows else 0.0
        tie_top = sum(1 for r in rows if abs(r["U_pre"] - top_pre) < 1e-6)
        rows.sort(key=lambda r: r["U_final"], reverse=True)
        self.last_debug = {
            "phi_warm_at_select": round(phi_warm, 4),
            "q_scale_at_select": round(phi_warm, 4),
            "eps": round(eps, 4),
            "tie_top": tie_top,
            "candidates": rows[:5],
        }
        return best[1], best[2], best[0]

    def rankings(self, state: Dict[str, Any],
                 behaviors: List[Dict[str, Any]],
                 available_needs: Optional[Set[str]] = None) -> List[Dict[str, Any]]:
        """全部行为打分视图（behavior_list 工具用）。"""
        eps = self.explore_epsilon(float(
            (state.get("goals", {}) or {}).get("g_relation", 0.5)))
        rows = []
        for act in behaviors:
            need = str(act.get("needs") or "").strip()
            capable = (not need) or (available_needs is not None
                                     and need in available_needs)
            rows.append({
                "id": act.get("id", ""),
                "label": act.get("label", ""),
                "category": act.get("category", ""),
                "proactive": bool(act.get("proactive")),
                "enabled": bool(act.get("enabled", True)),
                "needs": need,
                "available": capable,
                "requires": act.get("requires", {}),
                "emergent": capable and check_requires(act, state),
                "score": round(self.score(state, act, eps), 3),
                "q": round(float((state.get("q_table", {}) or {}).get(
                    act.get("id", ""), 0.0)), 3),
            })
        rows.sort(key=lambda r: r["score"], reverse=True)
        return rows
