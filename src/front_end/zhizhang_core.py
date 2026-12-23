"""Opt-in bridge for the single-owner text core. No chat/graph/memory hooks."""
import math
import os
from contextlib import nullcontext

from zhizhang_service import check, start_if_verified


def expression_for(state, style_params):
    """Read only numeric expression inputs. Never export the state or persona."""
    psi = {k: state.psi[k] for k in ("O", "C", "E", "A", "N")}
    emotions = {k: state.e[k] for k in ("happy", "sad", "angry", "fear", "love", "surprise")}
    for value in (*psi.values(), *emotions.values()):
        check(type(value) in (float, int) and math.isfinite(value) and 0 <= value <= 1)
    params = style_params(psi)
    dominant = max(emotions, key=emotions.get)
    if emotions[dominant] >= .05:
        if dominant in ("sad", "fear", "love"):
            return "gentle"
        if dominant == "angry":
            return "plain"
    if params["empathy"] > params["initiative"]:
        return "gentle"
    if params["initiative"] > params["caution"]:
        return "focus"
    return None


def start_for_owner(mind_engine, style_params, budget, *, network_scope=nullcontext):
    """Called explicitly by the local owner runtime with its existing model module.

    style_params is guard.persona.style_params. The engine is read on each
    friendly answer so changes take effect without persisting another profile.
    """
    if os.environ.get("ZHIZHANG_VERIFIED") != "1":
        return None
    check(os.environ.get("ZHIZHANG_HOST", "127.0.0.1") == "127.0.0.1")
    check(budget.HOST == "api.deepseek.com" and budget.MODEL == "deepseek-v4-pro")
    check(budget.DB.is_file() and budget.used() < budget.LIMIT)

    def config():
        return "https://" + budget.HOST, budget.credential(), budget.MODEL

    return start_if_verified(config, budget=budget, network_scope=network_scope,
                             expression=lambda: expression_for(mind_engine.state, style_params))
