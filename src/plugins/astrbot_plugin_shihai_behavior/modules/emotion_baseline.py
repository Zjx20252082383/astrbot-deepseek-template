"""情绪相对基线与语气映射（本地计算，零 Token）。

为什么需要它：

    情绪场方程 τ·de/dt = −e + κ·(s_ext + s_int) + η·ΣW·e
    稳态近似 e ≈ κ·s_ext，κ=0.8。

而 `s_ext` 来自 `classify.estimate_emotion` 的词表命中累加，日常聊天里
命中的权重多在 0.05–0.2，于是 e 常年停在 0.04–0.08。

这不是 bug，是输入刺激本来就弱。后果是：任何用绝对阈值判断"她此刻开心吗"
的设计都会全线失效——语音抽不到、语片加不出 emotion、意图包永远显示"开心4%"。

所以改看她自己的历史：这一次数值比平时高出多少个标准差。
0.042 若是平时的 1 倍标准差以上，那就是"今天不一样"，够用来驱动表达。

纯函数 + 一个滚动历史文件（200 条封顶），不依赖 AstrBot，可离线单测。
"""

from __future__ import annotations

import json
import math
import os
import tempfile
from typing import Any, Dict, List, Optional

KEEP = 200        # 滑动窗口：只留最近 200 条，相处久了也不会变迟钝
ALPHA = 0.12      # 指数平滑系数（越小越稳，越大越跟手）
MIN_SD = 0.012    # 标准差下限，避免历史太平导致 z 爆炸

# 分维度 z（2026-11-19 补）：
# 单一标量历史只能回答"她此刻整体有多”动“，回答不了"难过是不是比她自己平时重"。
# 六维各有各的量级（sad 常态 0.5+、happy 常态 0.3+、fear/surprise 常在 0.05 附近），
# 用同一个 sd 下限会让 fear 的 z 常年虚高、sad 的 z 常年被压平，所以逐维给下限和冷启动中枢。
MIN_SD_DIM: Dict[str, float] = {
    "happy": 0.030, "sad": 0.080, "angry": 0.050,
    "love": 0.040, "fear": 0.030, "surprise": 0.030,
}
# 冷启动中枢：前 COLD_N 条没有可信历史，先用实测常态值当基线，
# 否则 sad 长期停在 0.9 会被 (0.9-0.05)/0.02=42 这种离谱 z 直接顶到"过载"。
COLD_DIM_MEAN: Dict[str, float] = {
    "happy": 0.05, "sad": 0.35, "angry": 0.15,
    "love": 0.15, "fear": 0.03, "surprise": 0.05,
}

# 双速情绪场（§4）：
#   e_fast  = 瞬时反应（τ≈2轮），对当前对话的即时情绪反应，衰减快
#   e_slow  = 长期心境（τ≈30轮），长期情绪基线，衰减慢
# 用 e_fast 做语气控制，用 e_slow 做记忆检索偏置。
# 解决"一次吵架就让性格大变"的漂移问题。
FAST_WINDOW = 3   # e_fast：最近 3 轮的平均值
FAST_ALPHA = 0.5  # e_fast 的指数平滑系数（大，快速跟手）

# 冷启动：前 COLD_N 条还没有可信的历史，此时不能拿 3 条样本算标准差——
# 否则一条稍强的消息就能让 z 飙到 3.0，语音立刻误触发。
# 先用一组固定基线（mean=0.05 / sd=0.02，取自真实数据的长期中枢），
# 攒够样本再切动态。
COLD_N = 20
COLD_MEAN = 0.05
COLD_SD = 0.02

# 情绪维度 → 中文
E_CN = {"happy": "开心", "sad": "难过", "angry": "生气",
        "fear": "害怕", "love": "依恋", "surprise": "惊讶"}

# (主导情绪, 强度档) → 语音语气描述。
# 这段话直接进 TTS 的演出提示，所以必须是"怎么说"而不是"什么情绪"——
# 「开心」这种标签喂给 TTS 没用，「带笑、尾音上扬」才有用。
VOICE_TONE: Dict[tuple, str] = {
    ("happy", "strong"): "开心带笑，语速偏快，尾音上扬",
    ("happy", "mid"):    "轻松，带着一点笑意",
    ("happy", "weak"):   "平静里透点愉快",
    ("sad", "strong"):   "低落，声音有点闷，带一声叹息",
    ("sad", "mid"):      "心情不太好，语速慢下来",
    ("sad", "weak"):     "淡淡的，不提不起劲",
    ("angry", "strong"): "有点冲，语速快，尾音短促",
    ("angry", "mid"):    "不太高兴，语气硬一点",
    ("love", "strong"):  "很软，语速慢，像在耳边说",
    ("love", "mid"):     "温和亲近，带点撒娇",
    ("fear", "strong"):  "有点慌，声音发紧",
    ("surprise", "strong"): "惊讶，语调扬起",
}
TONE_DEFAULT = "自然说话，语速和平时一样"


# ---------- 持久化 ----------

def _load(path: str) -> Dict[str, Any]:
    """返回 {"hist": [...], "dims": {dim: [...]}}。

    旧文件只有 {"hist": [...]}，dims 缺失时补空，向后兼容。
    """
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, list):      # 更早的裸数组格式
            data = {"hist": data}
        if not isinstance(data, dict):
            return {"hist": [], "dims": {}}
        hist = [float(x) for x in data.get("hist", [])
                if isinstance(x, (int, float))]
        dims: Dict[str, List[float]] = {}
        for k, v in (data.get("dims") or {}).items():
            if isinstance(v, list):
                dims[str(k)] = [float(x) for x in v
                                if isinstance(x, (int, float))]
        return {"hist": hist, "dims": dims}
    except (OSError, ValueError, TypeError):
        return {"hist": [], "dims": {}}


def _save(path: str, hist: List[float],
          dims: Optional[Dict[str, List[float]]] = None) -> None:
    try:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        payload: Dict[str, Any] = {"hist": hist[-KEEP:]}
        if dims:
            payload["dims"] = {
                k: v[-KEEP:] for k, v in dims.items() if v
            }
        fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path) or ".", suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False)
        os.replace(tmp, path)
    except OSError:
        pass


# ---------- 纯计算 ----------

def mean(hist: List[float], alpha: float = ALPHA) -> float:
    """指数平滑均值。最近的值权重更高，但不至于被单次尖峰带跑。"""
    if not hist:
        return 0.0
    m = hist[0]
    for x in hist[1:]:
        m = alpha * x + (1.0 - alpha) * m
    return m


def std(hist: List[float], alpha: float = ALPHA) -> float:
    if len(hist) < 3:
        return MIN_SD
    m = mean(hist, alpha)
    var = 0.0
    w = 1.0
    tot = 0.0
    for x in reversed(hist):
        var += w * (x - m) ** 2
        tot += w
        w *= (1.0 - alpha)
    return max(math.sqrt(var / max(tot, 1e-9)), MIN_SD)


def zscore(hist: List[float], value: float) -> float:
    """这次比平时高/低多少个标准差。

    样本不足 COLD_N 时用固定基线，不拿小样本估方差 —— 三条记录算出来的
    标准差可能只有 0.01，一条普通消息就能算出 z=3，语音会当场误触发。
    """
    v = float(value)
    if len(hist) < COLD_N:
        return (v - COLD_MEAN) / COLD_SD
    return (v - mean(hist)) / std(hist)


def level(z: float) -> str:
    """z → 强度档。用于语气映射与语片判断。"""
    if abs(z) >= 1.5:
        return "strong"
    if abs(z) >= 0.6:
        return "mid"
    return "weak"


# ---------- 对外入口 ----------

class EmotionBaseline:
    """一个薄壳，把"记录 + 打分"包成对象，调用方不用管文件细节。

    双速情绪场：
      e_fast  = 瞬时反应（最近 FAST_WINDOW 轮），用于语气控制
      e_slow  = 长期心境（滚动 KEEP 条），用于记忆检索偏置
    """

    def __init__(self, path: str):
        self.path = path
        _data = _load(path)
        self.hist: List[float] = _data["hist"]
        self.dims: Dict[str, List[float]] = _data["dims"]
        # e_fast：只留最近 FAST_WINDOW 条，快速衰减
        self.fast_hist = self.hist[-FAST_WINDOW:] if self.hist else []

    # ---------- 分维度相对判断（文字侧也用这条） ----------

    def peek_dim(self, dim: str, value: float) -> float:
        """某一维相对她自己历史高/低多少个标准差。只读，不写盘。"""
        v = float(value or 0.0)
        h = self.dims.get(dim) or []
        if len(h) < COLD_N:
            # 冷启动没有可信历史，就不该撒谎。返回 0 会让调用方退回绝对水位，
            # 而不是用一个猜出来的中枢和猜出来的标准差硬算 z——
            # 实测 (0.60-0.05)/0.030=18 会把一句夸奖判成"压不住了"。
            return 0.0
        m = mean(h, ALPHA)
        sd = max(std(h, ALPHA), MIN_SD_DIM.get(dim, MIN_SD))
        return (v - m) / sd

    def observe_dim(self, dim: str, value: float) -> float:
        """记一维采样并返回该维 z。"""
        v = float(value or 0.0)
        z = self.peek_dim(dim, v)
        h = self.dims.setdefault(dim, [])
        h.append(v)
        if len(h) > KEEP * 2:
            self.dims[dim] = h[-KEEP:]
        return z

    def observe_all_dims(self, e: Dict[str, Any]) -> Dict[str, float]:
        """六维一起打点，返回 {dim: z}。一次写盘。"""
        zs: Dict[str, float] = {}
        if not isinstance(e, dict):
            return zs
        for k, val in e.items():
            try:
                zs[str(k)] = self.observe_dim(str(k), float(val))
            except (TypeError, ValueError):
                continue
        _save(self.path, self.hist, self.dims)
        return zs

    def observe(self, e_dom_value: float,
                e: Optional[Dict[str, Any]] = None) -> float:
        """记一次采样，返回主导维相对历史的 z。

        传 e（六维字典）时顺带打点分维历史：文字与语音的相对判断都要靠它，
        只记标量的话分维 z 永远停在冷启动。一次写盘，不重复落盘。
        """
        v = float(e_dom_value or 0.0)
        z = zscore(self.hist, v)
        self.hist.append(v)
        if len(self.hist) > KEEP * 2:
            self.hist = self.hist[-KEEP:]
        # 更新 e_fast：最近 FAST_WINDOW 条
        self.fast_hist.append(v)
        if len(self.fast_hist) > FAST_WINDOW:
            self.fast_hist = self.fast_hist[-FAST_WINDOW:]
        if isinstance(e, dict):
            for k, val in e.items():
                try:
                    self.observe_dim(str(k), float(val))
                except (TypeError, ValueError):
                    continue
        _save(self.path, self.hist, self.dims)
        return z

    def peek(self, e_dom_value: float) -> float:
        """只看不打点（注入渲染用，避免每轮都写盘）。"""
        return zscore(self.hist, float(e_dom_value))

    def fast_value(self, e_dom_value: float) -> float:
        """e_fast：瞬时反应值（最近 FAST_WINDOW 轮的指数平滑）。

        用于语气控制：当前该用什么语气说话。
        """
        if not self.fast_hist:
            return float(e_dom_value or 0.0)
        # 指数平滑：最新值权重高，快速跟手
        v = float(self.fast_hist[0])
        for x in self.fast_hist[1:]:
            v = FAST_ALPHA * x + (1.0 - FAST_ALPHA) * v
        return v

    def slow_value(self) -> float:
        """e_slow：长期心境值（滚动历史的指数平滑均值）。

        用于记忆检索偏置：长期心境影响记忆召回的权重。
        空窗口时返回冷启动均值 COLD_MEAN（0.05），不是 0.0——
        否则 zscore 会算出 (0.0 - 0.05) / 0.02 = -2.5，把空历史误判成"心情极差"。
        """
        if not self.hist:
            return COLD_MEAN  # 冷启动均值，不是 0.0
        return mean(self.hist, ALPHA)

    def tone(self, e_dom: str, e_dom_value: float) -> str:
        """当前该用什么语气说话。本地算，不问 LLM。

        双速情绪场：语气控制用 e_fast（瞬时反应，最近 FAST_WINDOW 轮），
        而不是单次的 e_dom_value。这样更跟手——上一轮还在笑，这一轮
        即使情绪值降了一点，语气还能保持一点笑意。

        z 改成**分维度**计算（2026-11-19）：文字侧意图包也用同一套分维 z，
        两条线从此标准一致，不会出现语音平静、文字激动的言行不一。
        """
        # 该维的"近期值"：用该维自己的历史，不用全局 fast_hist。
        # fast_hist 记的是"主导维"的序列，跨维复用会把 sad 的历史
        # 套到 happy 的当前值上，算出虚假的巨大 z（实测踩过）。
        _h = self.dims.get(e_dom) or []
        if _h:
            _recent = _h[-FAST_WINDOW:]
            fast_v = sum(_recent) / float(len(_recent))
            # 一半看近期、一半看当轮，兼顾跟手与稳定
            fast_v = 0.5 * fast_v + 0.5 * float(e_dom_value or 0.0)
        else:
            fast_v = float(e_dom_value or 0.0)
        try:
            z = self.peek_dim(e_dom, fast_v)
        except Exception:            # noqa: BLE001 - 基线异常退回标量历史
            z = self.peek(fast_v)
        # 绝对水位安全阀：平时就一直这么低落也不能被她自己的基线抹平
        _abs_th = {"sad": 0.70, "angry": 0.70, "fear": 0.55}.get(e_dom)
        if _abs_th is not None and float(e_dom_value or 0.0) >= _abs_th:
            return VOICE_TONE.get((e_dom, "strong"), TONE_DEFAULT)
        lv = level(z)
        # 负向偏离（比平时还低）时不套用正向语气
        if z < -0.6:
            return VOICE_TONE.get(("sad", "mid"), TONE_DEFAULT)
        return VOICE_TONE.get((e_dom, lv), TONE_DEFAULT)

    def label(self, e_dom: str, e_dom_value: float) -> str:
        """给提示词用的一行：不是百分比，是"比平时高/低"。

        记忆检索偏置用 e_slow（长期心境），不是 e_fast。
        这样长期心境影响记忆召回，但瞬时波动不影响记忆权重。
        """
        # 记忆偏置用 e_slow（长期心境）
        slow_v = self.slow_value()
        z = self.peek(slow_v)
        name = E_CN.get(e_dom, e_dom)
        if z >= 1.5:
            return f"{name}，比平时明显高"
        if z >= 0.6:
            return f"{name}，比平时高一些"
        if z <= -0.6:
            return f"偏平静，{name}比平时还低"
        return f"{name}，和平时差不多"


def tone_of(e_dom: str, e_dom_value: float, baseline: Any = None) -> str:
    """无状态兜底：拿不到基线时给一条中性语气，不要编造。"""
    if baseline is not None:
        try:
            return baseline.tone(e_dom, e_dom_value)
        except Exception:  # noqa: BLE001
            pass
    return TONE_DEFAULT
