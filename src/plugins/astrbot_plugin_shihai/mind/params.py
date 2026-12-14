"""θ 参数覆盖层（params.json）：运行时热加载 + 变更台账。

为什么单独做这一层，而不是改 AstrBot 插件配置：

- 插件配置（``data/config/astrbot_plugin_shihai_config.json``）改一次要重启进程；
- θ 的定位是"每周小步调一次"，不能每次都重启，也不能每次都改配置再等重启；
- 每次变更必须留痕（旧值 / 新值 / 触发信号 / 样本量），否则观测台的曲线跨版本
  不可比，"可调"就变成了"可赖账"（计划书 4.7 节的约定）。

约定：

- ``params.json`` 与 state 放同一目录（默认 ``data/plugin_data/shihai/``）；
- 键名与 ``engine.PARAM_META`` 一致；越界值直接拒绝并记 warn，不静默生效；
- 文件不存在 = 无覆盖，一切按插件配置走（向后兼容，删掉这个文件就回到原状）；
- 每 tick 只看 mtime，变了才重新读，不改就不产生任何 IO。
"""

from __future__ import annotations

import json
import logging
import os
import time
from typing import Any, Dict, List, Tuple

logger = logging.getLogger("shihai.params")

PARAMS_FILE = "params.json"
HISTORY_FILE = "params_history.jsonl"

# θ 的 15 个标量：六个弛豫时间 + 五个动力学系数 + 四类节点衰减率。
# 这是落进 params.json 的白名单；不在表里的键一律忽略（防止手滑改坏别的参数）。
THETA_KEYS: Tuple[str, ...] = (
    "tau_happy", "tau_sad", "tau_angry", "tau_fear", "tau_love", "tau_surprise",
    "kappa", "eta_relax", "gamma_hebbian", "theta_act", "w_max",
    "lambda_fact", "lambda_event", "lambda_emotion", "lambda_highlight",
)


def _bounds(key: str) -> Tuple[float, float, bool]:
    """上下界从 engine.PARAM_META 取（延迟导入，避免模块级循环引用）。"""
    from .engine import PARAM_META

    lo, hi, is_int, _desc = PARAM_META[key]
    return float(lo), float(hi), bool(is_int)


def _clamp(v: float, lo: float, hi: float) -> float:
    return lo if v < lo else (hi if v > hi else v)


def snapshot(engine) -> Dict[str, float]:
    """引擎当前实际生效的 θ（用于记账与比对）。"""
    from .emotion import LAMBDA_TYPE

    tau = getattr(engine.emotion, "tau", {}) or {}
    out: Dict[str, float] = {
        "tau_happy": float(tau.get("happy", 0.0)),
        "tau_sad": float(tau.get("sad", 0.0)),
        "tau_angry": float(tau.get("angry", 0.0)),
        "tau_fear": float(tau.get("fear", 0.0)),
        "tau_love": float(tau.get("love", 0.0)),
        "tau_surprise": float(tau.get("surprise", 0.0)),
        "kappa": float(getattr(engine.emotion, "kappa", 0.0)),
        "eta_relax": float(getattr(engine.emotion, "eta", 0.0)),
        "gamma_hebbian": float(getattr(engine.graph, "gamma", 0.0)),
        "theta_act": float(getattr(engine.graph, "theta_act", 0.0)),
        "w_max": float(getattr(engine.graph, "w_max", 0.0)),
        "lambda_fact": float(LAMBDA_TYPE.get("fact", 0.0)),
        "lambda_event": float(LAMBDA_TYPE.get("event", 0.0)),
        "lambda_emotion": float(LAMBDA_TYPE.get("emotion", 0.0)),
        "lambda_highlight": float(LAMBDA_TYPE.get("highlight", 0.0)),
    }
    return out


def _apply_one(engine, key: str, val: float) -> bool:
    if key.startswith("tau_"):
        dim = key[4:]
        tau = getattr(engine.emotion, "tau", None)
        if not isinstance(tau, dict) or dim not in tau:
            return False
        tau[dim] = max(0.1, float(val))
        return True
    if key == "kappa":
        engine.emotion.kappa = max(0.0, float(val))
        return True
    if key == "eta_relax":
        engine.emotion.eta = max(0.0, float(val))
        return True
    if key == "gamma_hebbian":
        engine.graph.gamma = max(0.0, float(val))
        return True
    if key == "theta_act":
        engine.graph.theta_act = max(0.0, float(val))
        return True
    if key == "w_max":
        engine.graph.w_max = max(0.1, float(val))
        return True
    if key.startswith("lambda_"):
        from .emotion import LAMBDA_TYPE

        dim = key[7:]
        if dim not in LAMBDA_TYPE:
            return False
        LAMBDA_TYPE[dim] = max(0.0, float(val))
        return True
    return False


def sanitize(raw: Dict[str, Any]) -> Tuple[Dict[str, float], List[str]]:
    """白名单 + 上下界校验；返回 (可用值, 被拒键)。"""
    clean: Dict[str, float] = {}
    rejected: List[str] = []
    if not isinstance(raw, dict):
        return clean, ["<root 不是对象>"]

    # 允许把值包一层 "theta" 再写，方便将来放别的字段
    payload = raw.get("theta") if isinstance(raw.get("theta"), dict) else raw

    for key, val in payload.items():
        if key not in THETA_KEYS:
            continue
        try:
            num = float(val)
        except (TypeError, ValueError):
            rejected.append(key)
            continue
        try:
            lo, hi, is_int = _bounds(key)
        except Exception:
            lo, hi, is_int = 0.0, 1.0e9, False
        if num < lo or num > hi:
            rejected.append(key)
            continue
        clean[key] = float(int(num)) if is_int else num
    return clean, rejected


def load(dir_path: str) -> Tuple[Dict[str, float], float, List[str]]:
    """读 params.json；返回 (θ, mtime, 被拒键)。文件不存在返回空。"""
    path = os.path.join(dir_path, PARAMS_FILE)
    if not os.path.exists(path):
        return {}, 0.0, []
    try:
        with open(path, "r", encoding="utf-8") as f:
            raw = json.load(f)
        mtime = os.path.getmtime(path)
    except Exception as exc:
        logger.warning("[θ] params.json 读取失败，本轮忽略：%s", exc)
        return {}, 0.0, []
    clean, rejected = sanitize(raw)
    if rejected:
        logger.warning("[θ] 这些键被拒（越界或不认识）：%s", ",".join(sorted(rejected)))
    return clean, mtime, rejected


def apply_to_engine(engine, theta: Dict[str, float], reason: str = "",
                    signal: str = "", samples: int = 0,
                    record: bool = True) -> Dict[str, float]:
    """把 θ 应用到引擎；返回实际改动的键（旧值）。"""
    before = snapshot(engine)
    changed: Dict[str, float] = {}
    for key, val in theta.items():
        if _apply_one(engine, key, val):
            if abs(before.get(key, val) - val) > 1e-9:
                changed[key] = before.get(key, val)
    if changed and record:
        dir_path = getattr(engine, "_theta_dir", "") or ""
        if dir_path:
            record_change(dir_path, changed, theta, reason, signal, samples)
    if changed:
        logger.info("[θ] 生效 %d 项：%s（%s）", len(changed), changed, reason or "reload")
    return changed


def record_change(dir_path: str, olds: Dict[str, float], theta: Dict[str, float],
                  reason: str, signal: str, samples: int) -> None:
    """追加一行台账。失败只记日志，不影响主循环。"""
    row = {
        "at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "ts": time.time(),
        "olds": olds,
        "news": {k: theta.get(k) for k in olds},
        "reason": reason,
        "signal": signal,
        "samples": int(samples),
    }
    try:
        with open(os.path.join(dir_path, HISTORY_FILE), "a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    except Exception as exc:
        logger.warning("[θ] 台账写入失败：%s", exc)


def reload_if_changed(engine, last_mtime: float) -> float:
    """每 tick 调一次：mtime 没变就直接返回，变了才热应用。"""
    dir_path = getattr(engine, "_theta_dir", "") or ""
    if not dir_path:
        return last_mtime
    theta, mtime, _rejected = load(dir_path)
    if mtime <= 0 or abs(mtime - float(last_mtime or 0.0)) < 1e-6:
        return last_mtime
    apply_to_engine(engine, theta, reason="mtime", signal="params.json 变更", record=True)
    return mtime
