"""意图包组装与格式化（输出协议：动力学内核 → LLM）。§12.1/§12.5 瘦身版。

    I_t = { G_active,  E_t,  M*_t,  intent-type }

- G_active   : 高激活记忆节点列表（主动开口时锚点排第一；被动 3 条 / 主动 4 条，
              每条带大概时间——时间纪律与一致性守护 I1 依赖这个标签）。
              节点 ID 与激活值不再打印：来源可指回由代码校验（锚点闸）保证，
              打印出来既费 Token 又诱导模型"报数值"。
- E_t        : 状态断言一行——主导情绪+强度，另带 ≥0.25 的次情绪（≤2 个）。
              不再给六维全向量：§12.1 意图包不含完整情绪向量，
              LLM 看得越少，越不容易把"此刻"编成"一直"。
- M*_t       : 主导动机（主动=行为标签；被动=g 向量最高维）
- P_t        : 念头强度只留在 dict 里供 Web/审计，不再拼进提示词——
              开口决策已在内核完成，P_t 对语言生成没有信息量（§12.5）。

省 Token 口径（§12.5 提示词瘦身）：被动意图包 ≤200 字；指令只留
"情绪一句、记忆引用一句、边界一句"，由 main.py 的 intent_instruction_* 提供。
"""

from __future__ import annotations

from typing import Any, Dict, Optional

_E_CN = {"happy": "开心", "sad": "难过", "angry": "生气",
         "fear": "害怕", "love": "依恋", "surprise": "惊讶"}

_MOTIVE_CN = {
    "g_relation": "维持跟鑫鑫的关系",
    "g_memory": "整理巩固记忆",
    "g_self": "自我表达与成长",
    "g_avoid": "回避冲突、避免被讨厌",
}

# 关系档位：由 psi.A 与 g_relation 共同决定。
# "在他面前卸下防备"原来是写死在人格提示词里的强声明，与 psi/g 会分叉——
# 关系数据往下掉、提示词还在说"卸下防备"，行为叙事就割裂了。
# 改成：提示词只指路（"看你们此刻有多近"），具体档位由这里按状态算出来。
# closeness = 0.5*psi.A + 0.5*g_relation：A 是慢变量（人格亲和性），
# g_relation 是活的关系强度，各占一半，任一边掉下来防备就会变厚。
_REL_BANDS = (
    (0.78, "很近", "在他面前不用收着，防备可以放下，话说得软一点也行"),
    (0.60, "亲近", "可以松一点，偶尔撒个娇也不奇怪"),
    (0.42, "有点距离", "话留分寸，别急着贴太近"),
    (0.00, "还远", "客气些，先别卸防备"),
)


def _relation_band(closeness: float) -> tuple:
    """closeness ∈ [0,1] → (档位词, 行为含义一句话)。纯映射，无滞回。"""
    v = max(0.0, min(1.0, float(closeness)))
    for th, label, desc in _REL_BANDS:
        if v >= th:
            return label, desc
    return _REL_BANDS[-1][1], _REL_BANDS[-1][2]


# 说话形态 → 给 LLM 的硬约束。这是"本地决定说什么"的落点：
# 形态由行为决定，LLM 只负责把这一句填得像个活人。
_SPEECH_KIND_CN = {
    "chat": "一句轻的搭话，不超过 15 字，不携带任何待办、约定或要求。",
    "remind": "先点出答应过的事，再说时间。对方听完必须知道「是什么事、什么时候」。",
    "share": "分享你手上这个东西（画/歌/片段）。不要借机提任何要求。",
}


def assemble(state: Dict[str, Any], intent_type: str = "被动应答",
             action: Optional[Dict[str, Any]] = None,
             anchor: Optional[Dict[str, Any]] = None,
             baseline=None) -> Dict[str, Any]:
    """从 z(t) 快照组装意图包。state 为 mind_state.json 的内容。

    baseline 传入 EmotionBaseline 时，档位判断同时看绝对水位与她自己的历史
    （与语音语气共用一条相对标准）；传 None 退化为纯绝对判断。
    """
    g_active: list = list(state.get("g_active", []) or [])
    # 主动开口时，这次的事由（锚点）排第一位（带时间标签）
    node = str((anchor or {}).get("node", "") or "")
    if node:
        g_active = [m for m in g_active if m.get("id") != node]
        content = str((anchor or {}).get("content", "") or "")
        if content:
            g_active.insert(0, {"id": node, "content": content[:120],
                                "when": str((anchor or {}).get("when", "") or ""),
                                "a": 1.0})
    cap = 3 if intent_type == "被动应答" else 4
    e = state.get("e", {}) or {}
    e_values = [float(v) for v in e.values()] or [0.0]
    e_dom = max(e, key=lambda k: float(e.get(k, 0.0))) if e else "calm"
    # 情绪场的实际工作区间是 0.01~0.05（happy 平静基线约 0.010、love 约 0.030），
    # 不是直觉上的 0~1。原来这里按 0.25 卡 secondary、按 2 位小数报 intensity，
    # 于是 secondary 永远为空、"0.01" 也没法让模型知道这是浓是淡。改成按实测
    # 量级分档，并让模型看到档位词而不只是一个裸数字。
    # 档位表统一由 _LEVEL_BANDS 提供（六档 + 回差），此处不再重复定义。
    _peak = max(e_values)
    level = _affect_level(_peak, key="dominant", baseline=baseline, dim=e_dom)
    # 六维各算一次档位：文字侧从此和语音侧共用"相对她自己的历史"这条标准，
    # 避免语音听起来平静、文字写着激动这种言行不一。
    e_levels: Dict[str, str] = {}
    for _d, _v in e.items():
        try:
            e_levels[str(_d)] = _affect_level(
                float(_v), baseline=baseline, dim=str(_d))
        except (TypeError, ValueError):
            continue
    # 过载是行为信号，不只是形容词：负面主导维到达绝对水位就要中断任务。
    overload = bool(e_levels.get(e_dom) == "过载")
    # 次要情绪的下限与"微起"档位对齐：低于它就不值得报给模型
    _SECONDARY_MIN = _LEVEL_BANDS[1][1]
    secondary = [(d, round(float(e.get(d, 0.0)), 3)) for d in sorted(
        (k for k in e if k != e_dom and float(e.get(k, 0.0)) >= _SECONDARY_MIN),
        key=lambda k: float(e.get(k, 0.0)), reverse=True)][:2]
    if action:
        motive = str(action.get("label", "主动开口"))
        motive_src = str(action.get("id", ""))
    else:
        goals = state.get("goals", {}) or {}
        # g_avoid 是"回避系数"，不是动机：它在 π 里当惩罚项用，值高只说明
        # 最近怕说错话，不该变成"每一轮的动机都是回避冲突"。选动机时排掉它。
        drv = {k: float(v) for k, v in goals.items() if k != "g_avoid"}
        g_top = max(drv, key=lambda k: drv[k]) if drv else "g_relation"
        motive = _MOTIVE_CN.get(g_top, g_top)
        motive_src = g_top
    # 说话形态：主动行为由行为表决定，被动应答统一按 chat 之外处理（不在此约束）
    if action:
        kind = str(action.get("speech_kind") or "").strip()
        if kind not in _SPEECH_KIND_CN:
            kind = "chat"
    else:
        kind = ""
    theta = state.get("theta", {}) or {}
    # 关系档位：读 psi.A 与 g_relation。缺字段时回落到出厂值（A=0.70、g_relation=0.60），
     # 不因状态文件残缺而报错——意图包挂掉会打断整轮对话。
    psi = state.get("psi", {}) or {}
    goals_all = state.get("goals", {}) or {}
    try:
        _a = float(psi.get("A", 0.70))
    except (TypeError, ValueError):
        _a = 0.70
    try:
        _gr = float(goals_all.get("g_relation", 0.60))
    except (TypeError, ValueError):
        _gr = 0.60
    closeness = max(0.0, min(1.0, 0.5 * _a + 0.5 * _gr))
    rel_label, rel_desc = _relation_band(closeness)
    return {
        "G_active": g_active[:cap],
        "recent_talks": list(state.get("recent_talks", []) or [])[:3],
        "E_t": {
            "dominant": e_dom,
            "intensity": round(_peak, 3),
            "level": level,
            "levels": e_levels,
            "overload": overload,
            "secondary": secondary,
        },
        "M_t": {"motive": motive, "source": motive_src,
                "g": state.get("goals", {})},
        "P_t": {
            "urge": round(float(state.get("urge", 0.0)), 2),
            "threshold": round(float(theta.get("fire_threshold", 2.1))
                               + float(theta.get("streak_gate", 0.0)), 2),
        },
        "R_t": {"closeness": round(closeness, 3),
                "band": rel_label, "desc": rel_desc},
        "intent_type": intent_type,
        "speech_kind": kind,
    }


def _who(row: Dict[str, Any]) -> str:
    """给记忆标主语：对方说的话不是"我"的经历，避免生成时把他的话写成自己的。"""
    sender = str(row.get("sender", "owner") or "owner")
    return "我说的：" if sender == "bot" else "鑫鑫说："


# 档位边界（进入阈值）。情绪场在工作点 0.02 / 0.05 附近本来就会小幅漂移，
# 若按单点阈值判定，"平静/微起"会一轮一跳，模型看到的档位词跟着抖，日志里
# 像"情绪不稳定"，实际只是阈值噪声。所以降档要回落到 进入阈值 × 0.7 才生效，
# 升档仍是原阈值。回差 30% 与情绪场自身的日间波动幅度同量级。
# 档位边界（进入阈值），六档。
# 2026-11-19 重定标：原先三刀 0.02/0.05/0.15，0.15 以上一律叫"强烈"，分档在高温区失效。
# 现六档：0.05 / 0.15 / 0.35 / 0.50 / 0.70，加末档"过载"。
#   "过载"不是一个形容词，是行为阈值：sad/angry 到了就要中断任务先处理情绪，
#   别一边心里过载一边还在替人查天气。
_ABS_BANDS = (("平静", 0.05), ("微起", 0.15), ("明显", 0.35),
              ("很重", 0.50), ("压不住了", 0.70), ("过载", float("inf")))
_LEVEL_BANDS = _ABS_BANDS      # 兼容旧名：外部仍按 _LEVEL_BANDS 读档名

# 相对维度（z）的档位边界。与绝对档同等分段，同一套档名，
# 这样文字（意图包）和语音（TTS 语气）用的是同一条标准，不再一个看绝对值一个看标准差。
_Z_BANDS = (("平静", 0.30), ("微起", 0.70), ("明显", 1.20),
            ("很重", 2.00), ("压不住了", 3.00), ("过载", float("inf")))

# 过载只看绝对水位、不看 z：她"平时就一直这么难受"时基线会把痛苦吞成"和平时差不多"，
# 但绝对水位已经到了就必须按过载处理，不能被相对判断抹平。
_OVERLOAD_ABS = {"sad": 0.70, "angry": 0.70, "fear": 0.55}

_LEVEL_EXIT = 0.7
_LEVEL_CACHE: Dict[str, str] = {}


def _band_index(label: str) -> int:
    return next((i for i, (lab, _) in enumerate(_LEVEL_BANDS) if lab == label), -1)


def _band_of(score: float, bands) -> str:
    """score < 该档阈值 → 落在该档。"""
    return next(lab for lab, th in bands if score < th)


def _abs_level(v: float, key: str = "") -> str:
    """纯绝对水位定档（含滞回）。"""
    v = float(v)
    prev = _LEVEL_CACHE.get(key) if key else None
    idx = _band_index(prev) if prev else -1

    if idx is None or idx < 0:            # 首次定档：按进入阈值
        label = _band_of(v, _ABS_BANDS)
    else:
        label = _ABS_BANDS[idx][0]
        while True:                        # 升档：连续跨几档就升几档
            up = idx + 1
            if up < len(_ABS_BANDS) and v >= _ABS_BANDS[idx][1]:
                idx = up
                label = _ABS_BANDS[idx][0]
                continue
            break
        while True:                        # 降档：必须跌到 下界 × 0.7 以下
            down = idx - 1
            if down >= 0 and v < _ABS_BANDS[down][1] * _LEVEL_EXIT:
                idx = down
                label = _ABS_BANDS[idx][0]
                continue
            break
    if key:
        _LEVEL_CACHE[key] = label
    return label


def _rel_level(z: float, key: str = "") -> str:
    """相对她自己的历史定档：z 越大 = 偏离平时越远。负向 z 一律落"平静"。

    "过载"这一档不从这里产生——只能由 _OVERLOAD_ABS 的绝对水位触发。
    否则一句比平时格外开心的夸奖（z=10）就会被判成"过载"，把
    "开心到需要中断任务先顾自己"这种荒唐结论写进提示词。
    """
    z = float(z)
    if z <= 0:
        return "平静"
    # 缓存键加后缀：绝对档和相对档的阈值尺度不同，共用一个 key 会互相
    # 污染滞回（前一档是绝对的"很重"，反被当成 z=2.0 的近邻）。
    ckey = (key + ":rel") if key else ""
    prev = _LEVEL_CACHE.get(ckey) if ckey else None
    idx = _band_index(prev)
    label = _band_of(z, _Z_BANDS) if idx < 0 else _Z_BANDS[idx][0]
    if label == "过载":                  # 相对判断最高只到"压不住了"
        label = "压不住了"
    if ckey:
        _LEVEL_CACHE[ckey] = label
    return label


def _affect_level(v: float, key: str = "",
                  baseline=None, dim: str = "") -> str:
    """情绪值的语义档位。情绪场常态就在 0.01~0.05，按 0~1 读会误判成"没情绪"。

    两条判断叠加，取更严重的那个：
      · 绝对水位（_abs_level）：她此刻数值本身有多高，防止长期高位被基线吞掉；
      · 相对水位（_rel_level）：比她自己平时高多少个标准差，提供"今天不一样"的细腻度。
    只给 v 不传 baseline 时退化为纯绝对判断（老调用点行为不变）。
    """
    v = float(v)
    abs_label = _abs_level(v, key)

    if baseline is None or not dim:
        return _pos_rename(abs_label, dim)

    # 安全阀优先：绝对水位过线直接过载，不参与 z
    th = _OVERLOAD_ABS.get(dim)
    if th is not None and v >= th:
        if key:
            _LEVEL_CACHE[key] = "过载"
        return "过载"

    try:
        z = baseline.peek_dim(dim, v)
    except Exception:                    # 基线异常不能影响出话
        return _pos_rename(abs_label, dim)
    rel_label = _rel_level(z, key)
    label = rel_label if _band_index(rel_label) > _band_index(abs_label) else abs_label
    return _pos_rename(label, dim)


# 正面维度不能沿用负面的档名：一句夸奖算出来的高偏离若被写成"压不住了"，
# 提示词里就会出现"开心得压不住了"这种反话。名字换掉，档位索引不变。
_POS_NAMES = {
    "微起": "有点高兴", "明显": "挺开心", "很重": "很开心",
    "压不住了": "特别开心", "过载": "特别开心",
}


def _pos_rename(label: str, dim: str) -> str:
    if not dim or dim not in ("happy", "love"):
        return label
    return _POS_NAMES.get(label, label)


def format(pkg: Dict[str, Any]) -> str:
    """意图包 → 给 LLM 看的固定结构文本（§12.5：五行以内）。"""
    g_rows = "；".join(
        f"（{m.get('when', '')}）{_who(m)}{m.get('content', '')}"
        for m in pkg["G_active"]) or "无"
    talks = pkg.get("recent_talks") or []
    talk_rows = "；".join(
        f"{t.get('when', '')}{_who(t)}「{t.get('content', '')}」" for t in talks) or "（近期无记录）"
    e = pkg["E_t"]
    # 用档位词而不是百分数：百分数会让模型以为 3% 是"几乎没有情绪"，
    # 而这个系统的常态基线本身就只有 1%~3%。
    # 档位优先取 assemble() 算好的 levels（那里能拿到相对基线），
    # 取不到才退回纯绝对判断，保证老调用路径不报错。
    _lv = e.get("levels") or {}
    _dom_level = _lv.get(e['dominant']) or e.get('level') or _affect_level(e['intensity'])
    # 平静档不点名维度：情绪场工作点在 0.002~0.02，主导维只是"六个里最大的那个"，
    # 常有 angry 0.003 压过 happy 0.002 的噪声。报成"生气·平静"会让模型以为自己
    # 在气头上，凭空带出不耐烦。档位是平静就只说平静，维度名低于档位线不出口。
    if _dom_level == "平静":
        e_parts = ["平静"]
    else:
        e_parts = [f"{_E_CN.get(e['dominant'], e['dominant'])}·{_dom_level}"]
    e_parts += [f"{_E_CN.get(d, d)}·{_lv.get(d) or _affect_level(v)}"
                for d, v in e.get("secondary", [])]
    m = pkg["M_t"]
    # 关系档位：与"此刻情绪"并排，都在 req.prompt 末尾（不进 system_prompt，
    # 所以不改变缓存前缀）。人格提示词里那句"看你和他此刻有多近"指的就是这一行。
    _rel = pkg.get("R_t") or {}
    _rel_line = (f"\n此刻关系：{_rel['band']}（{_rel['desc']}）"
                 if _rel else "")
    body = (
        "【意图包】\n"
        f"最近聊过：{talk_rows}\n"
        f"记得的事：{g_rows}\n"
        f"此刻情绪：{'、'.join(e_parts)}"
        "（平静=平常，微起=心里有一点起伏，明显=情绪已经压过日常，"
        "很重=整个状态被它主导，压不住了=快兜不住了，"
        "过载=已经影响到你说话和做事，该先顾自己）"
        f"{_rel_line}\n"
        f"动机：{m['motive']}｜类型：{pkg['intent_type']}"
    )
    kind = str(pkg.get("speech_kind") or "")
    rule = _SPEECH_KIND_CN.get(kind)
    if rule:
        # 放在最后一行：这是硬约束，不是参考。位置越靠后模型越当回事。
        body += f"\n说话形态：{rule}"
    return body
