"""g(t) 目标向量漂移（论文 §10）。

g(t) 是 z(t) 的内生目标分量，属于核心动力学，留在 Core-Mind：
    g_relation 互动频繁时↑，久无互动缓降
    g_memory  深夜↑（梦境固化窗口）
    g_self    长时间没有自我表达时↑
    g_avoid   负反馈后↑，随后缓慢回落
行为插件（shihai_behavior）读取 g 参与 π 打分，但不写 g。
"""

from __future__ import annotations

from .state import MindState, clamp


REL_CONVERGE_RATE = 0.08  # g_relation 向实测关系强度收敛的速率（1/h）


def goal_drift(
    state: MindState, dt_hours: float, hour: int,
    interaction_recent: bool, negative_recent: bool,
    last_self_expression_age_h: float = 24.0,
    relation_strength: float | None = None,
) -> None:
    if dt_hours <= 0:
        return
    g = state.goals
    # g_relation：给了实测关系强度（§10.6 RelationshipMap）就向它收敛，
    # 否则退回原布尔推拉（只有"刚聊过/久无互动"，不区分和谁、多深）
    if relation_strength is not None:
        g["g_relation"] = clamp(
            g["g_relation"]
            + REL_CONVERGE_RATE * (relation_strength - g["g_relation"]) * dt_hours,
            0.0, 1.0)
    elif interaction_recent:
        g["g_relation"] = clamp(g["g_relation"] + 0.04 * dt_hours, 0.0, 1.0)
    else:
        g["g_relation"] = clamp(g["g_relation"] - 0.015 * dt_hours, 0.05, 1.0)
    # g_memory：深夜↑（梦境固化窗口 0-6 点）
    if 0 <= hour < 6:
        g["g_memory"] = clamp(g["g_memory"] + 0.06 * dt_hours, 0.0, 1.0)
    else:
        g["g_memory"] = clamp(g["g_memory"] - 0.008 * dt_hours, 0.05, 1.0)
    # g_self：超过一天没有自我表达时积攒表达欲。
    # 关键补丁：正在聊天本身就是自我表达，表达欲该被满足而不是继续攒。
    # 原实现只在"没有自我表达"方向单调递增，且 age 的时间戳从没被更新过，
    # 于是 g_self 恒定涨到 1.0 —— 意图包的"动机"每轮都取 max(g)=自我表达，
    # 变成一句没有信息量的固定话。
    if interaction_recent:
        g["g_self"] = clamp(g["g_self"] - 0.15 * dt_hours, 0.12, 1.0)
    else:
        g["g_self"] = clamp(
            g["g_self"] + 0.006 * dt_hours * min(4.0, last_self_expression_age_h / 12.0),
            0.0, 1.0)
    # g_avoid：负反馈后↑，随后缓慢回落
    # 原来是 "+0.10 每 tick"：negative_recent 窗口是 6 小时，一分钟一个 tick，
    # 十次就顶到 1.0；回落又只有 0.01/h。于是随手一句不顺耳能让她"怕说错话"
    # 挂好几天（实测 0.905），主动性被这个系数一路压着。改成按时间累积。
    if negative_recent:
        g["g_avoid"] = clamp(g["g_avoid"] + 0.06 * dt_hours, 0.0, 0.85)
    else:
        g["g_avoid"] = clamp(g["g_avoid"] - 0.02 * dt_hours, 0.05, 0.85)
