"""把「我对你有多熟」注入 prompt——只注入 AI 自己的主观状态。

## 为什么不是 IdentityGraph

IdentityGraph 想注入三样东西：昵称、`relation_to_owner`（"他是主人的室友"）、
`shared_topics`（"你们聊过确诊"）。这三样都不是"我的感受"，而是**关于第三方的事实**。

`privacy_gate` 是**被动**的：有人问到才判、才有机会拦。
`system_prompt` 里的提示是**主动**的：LLM 会自己决定什么时候提起来。
这是两条完全不同的泄露路径——门只拦"能不能说"，拦不住"被提示之后想说"。
凡是被写进 system_prompt 的东西，都是无条件的、随时可能被说出口的。

所以这个模块注入的东西必须满足一个条件：**它不属于任何第三方**。
"我对这个人有多熟"是 AI 自己的状态，说出去也不构成对谁的泄露。

## 数据源与为什么不能直接用 R

`relational.py` 的 R 本来就在算、本来就在衰减。但它**衰减到 R_MIN 而非到 0**，
速率是 `ALPHA+BETA = 0.374 h⁻¹`，实测（`step_once`，步长 0.5 h，无互动）：

    0.90 出发 → 0.5h 后 0.741 → 1.5h 跌破 0.6 → 3h 跌破 0.35 → 6h 到 0.150

也就是说**睡一觉就把人忘了**。直接拿 R 当熟悉度，用户体验是
"昨天还挺亲，今天像个陌生人"。所以这里多一层 `Familiarity`：
它记住"最熟到过什么程度"，按 7 天半衰期缓慢回落，不跟着瞬时 R 归零。

## 三条硬规则

1. **群里不注入**。私人关系的温度在群里说出来就是公告。
   附带好处：群聊里发言人（B）和回应接收者（A）可能不同（`@` 场景：
   "A 你周末来不来"由 B 发出、由 A 接收），而 R 记的是「AI ↔ 发言人」。
   此时注入"AI 对 B 有多熟"和这句话毫无关系，还会让 A 看到一个
   不属于他的熟络。群里不注入天然规避了这个归属错配。
2. **不注入数字**。R 是 0.62 这种话进 prompt，LLM 有可能直接说出来。只给词，不给量。
3. **隐私门判了 `mute` 时不注入**。这一轮本该沉默，加温只会让它更想说话。

关于 `gate_action`：只挡 `mute`，不挡 `safe`。这两个档位的语义完全不同——

- `safe` 是「这句与本系统无关」（`privacy_gate.py:34`），指令不注入，但
  **对话照常进行**，语气当然要给。
- `mute` 是「群里不表态」，这一轮的主旋律是不开口，加温会跟它打架。

规则放在本模块里（`_NO_BOOST_ACTIONS`），调用方只透传档位名，不用自己
记住哪个档该闭嘴。
"""

from __future__ import annotations

import json
import math
import os
import time
from pathlib import Path
from typing import Any, Dict

# (下限, 说法)。从高到低匹配，第一命中即用。
_BANDS = (
    (0.85, "很熟，说话可以随便些，不用客套"),
    (0.60, "还算熟，语气自然一点，别太生分"),
    (0.35, "刚认识不久，客气但不疏远"),
)

# 这些档位下不给语气加温：本轮的主旋律是不表态，加温会跟它打架。
_NO_BOOST_ACTIONS = ("mute",)


def band(r_value: float) -> str:
    """熟悉度 → 一句说法；低于最低档返回空串（不注入）。

    None 视为"还没有数据"，静默返回空；其他非数值一律抛错——
    上游 `_mem_relation` 只会返回 float，收到别的东西说明关系层坏了，
    不能在这里被静默吞掉。
    """
    if r_value is None:
        return ""
    if isinstance(r_value, bool) or not isinstance(r_value, (int, float)):
        raise TypeError(f"熟悉度必须是数值，收到 {type(r_value).__name__}: {r_value!r}")
    r = float(r_value)
    if not (0.0 <= r <= 1.0 + 1e-9):
        raise ValueError(f"熟悉度超出 [0,1]: {r}")
    for floor, phrase in _BANDS:
        if r >= floor:
            return phrase
    return ""


def build(r_value: float, is_private: bool, gate_action: str = "") -> str:
    """返回要拼进 prompt 的一行；不该注入时返回空串。

    r_value      熟悉度（`Familiarity.value(tag)`，不是瞬时 R）
    is_private   是否私聊（`event.is_private_chat()`）
    gate_action  这一轮隐私门判出的档位（assure/content/confirm/deflect/mute/safe）
    """
    if not is_private:
        return ""
    if str(gate_action or "") in _NO_BOOST_ACTIONS:
        return ""
    phrase = band(r_value)
    if not phrase:
        return ""
    return (
        f"（你对这个人：{phrase}。这是你自己的感受，不用说出来，"
        "也别把'我们很熟'这类话讲给对方听——那会显得在刻意套近乎。）"
    )


class Familiarity:
    """记忆中的"最熟到过什么程度"，按 7 天半衰期缓慢回落。

    只升不降是它的核心：瞬时 R 会因为几小时没说话掉到 0.15，
    但"我们曾经很熟"这件事不该跟着消失。回落足够慢，用户才不会觉得她隔夜失忆。

    两种备选方案被否掉的理由：

    - **`_MIN_R_FOR_BAND` 下限保护**（掉到 0.70 才降档）：只是一层迟滞，
      一天不聊仍会掉档，只是掉得晚一点。它治的是"抖"，不是"忘"。
    - **每次 update 乘 0.999**：这个衰减只在有互动时才发生，等于"不聊就不衰减"。
      一年不联系回来仍然很熟，也说不过去。

    按时间算、7 天半衰是折中：隔夜不变、一周缓降、两周回到陌生人。
    这个 168 小时是拍的，没有标定——等真实使用一段后再看要不要调。

    ## 已知局限：不感知负面事件

    `observe` 取 max，意味着**升得快、降得慢**：一次热聊能一步到位，
    而一段冷淡要等 7 天才回落。真实社交是反过来的（一次伤害能抵掉很多次善意）。

    现在做不到对称，原因是**数据源分不出"没聊"和"被冷落"**：
    `_mem_relation` 只给一个 R 标量，没人说话时 R 归零，被人骂一顿 R 也归零，
    两者在数值上一样。要区分必须拿到 `wins` 里的 valence，而那一层
    `relational.py` 没有向外暴露。

    所以这里只留一个显式口子 `cool()`，给人工干预用（主人说"别跟他太热络"）。
    不做自动检测——用 R 猜"是不是闹翻了"会误伤，代价比漏掉更高。
    """

    HALF_LIFE_H = 168.0  # 7 天

    def __init__(self, path) -> None:
        self.path = Path(path)
        self.items: Dict[str, Any] = {}
        self._load()

    def _load(self) -> None:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                self.items = raw
        except Exception:  # noqa: BLE001 - 读不到就当空表，不影响对话
            self.items = {}

    def save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.items, ensure_ascii=False),
                           encoding="utf-8")
            os.replace(tmp, self.path)
        except Exception:  # noqa: BLE001 - 落盘失败不能打断对话
            pass

    def value(self, tag: str, now: float | None = None) -> float:
        """当前熟悉度（按时间回落后）。没有记录返回 None 语义上的 0。"""
        row = self.items.get(str(tag or ""))
        if not isinstance(row, dict):
            return 0.0
        try:
            v = float(row.get("v") or 0.0)
            ts = float(row.get("ts") or 0.0)
        except (TypeError, ValueError):
            return 0.0
        now = float(now or time.time())
        dt_h = max(0.0, (now - ts) / 3600.0) if ts > 0 else 0.0
        return v * (0.5 ** (dt_h / self.HALF_LIFE_H))

    def observe(self, tag: str, r_value: float, now: float | None = None) -> float:
        """用瞬时 R 更新熟悉度：取 max（只升不降）。返回更新后的值。

        纠错冷却期（§社交深度）：如果 30 分钟内刚 cool 过，
        这段时间的 r_value 增益 ×0.3——恢复变慢，不是直接压绝对值。
        这样惩罚体现在"恢复速度"上，不会出现"cool 压下去、observe 立刻弹回来"的震荡。
        """
        tag = str(tag or "")
        if not tag:
            return 0.0
        try:
            r = float(r_value)
        except (TypeError, ValueError):
            return self.value(tag, now)
        now = float(now or time.time())
        # 纠错冷却期（§社交深度）：如果 30 分钟内刚 cool 过，
        # 这段时间的 r_value 增益乘以减速因子。
        # 减速因子由 cool() 设置：第一次 0.3，第二次 0.5，第三次 0.7。
        row = self.items.get(tag, {})
        cool_until = float(row.get("_cool_until", 0) or 0)
        if cool_until > now:
            factor = float(row.get("_cool_factor", 0.3) or 0.3)
            r = r * factor
        v = max(self.value(tag, now), r)
        self.items[tag] = {"v": round(v, 4), "ts": now}
        self.save()
        return v

    def cool(self, tag: str, to: float = 0.35, now: float | None = None) -> float:
        """显式降温：启动纠错冷却期，30 分钟内 observe 增益减速。

        设计选择（论文 §6.1 参数可解释）：
        - **固定窗口不刷新**：第一次 cool 设 30 分钟窗口，之后再 cool 不延长。
          否则用户连续纠错 5 次，窗口会被拉到 2.5 小时，变成永久惩罚。
        - **重复纠错边际递减**：第一次 ×0.3，第二次 ×0.5，第三次 ×0.7，
          之后不再加深。否则"总犯错却总被原谅"会显得关系没有记忆。
        """
        tag = str(tag or "")
        if not tag:
            return 0.0
        now = float(now or time.time())
        cur = self.value(tag, now)
        row = self.items.get(tag, {})
        # 固定窗口：如果已经在冷却期内，不刷新截止时间
        cool_until = float(row.get("_cool_until", 0) or 0)
        if cool_until <= now:
            # 第一次纠错：设 30 分钟窗口，初始减速因子 0.3
            row["_cool_until"] = now + 1800
            row["_cool_factor"] = 0.3
            row["_cool_count"] = 1
        else:
            # 重复纠错：边际递减（0.3 → 0.5 → 0.7 → 封顶）
            count = int(row.get("_cool_count", 1) or 1)
            count += 1
            row["_cool_count"] = count
            # 减速因子：第一次 0.3，第二次 0.5，第三次 0.7，之后不再加深
            factor = min(0.7, 0.3 + (count - 1) * 0.2)
            row["_cool_factor"] = factor
        row["ts"] = now
        self.items[tag] = row
        self.save()
        return cur
