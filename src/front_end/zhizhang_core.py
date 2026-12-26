"""Opt-in bridge for the single-owner text core. No chat/graph/memory hooks."""
import ipaddress
import math
import os
from contextlib import nullcontext

from zhizhang_service import ExpressionSource, check, start_if_verified


def expression_for(state, style_params):
    return expression_snapshot(state, style_params)[0]


def expression_snapshot(state, style_params):
    """Read only numeric expression inputs. Never export the state or persona."""
    psi = {k: state.psi[k] for k in ("O", "C", "E", "A", "N")}
    emotions = {k: state.e[k] for k in ("happy", "sad", "angry", "fear", "love", "surprise")}
    for value in (*psi.values(), *emotions.values()):
        check(type(value) in (float, int) and math.isfinite(value) and 0 <= value <= 1)
    params = style_params(psi)
    hints = []
    if params["sentence_len"] < .7:
        hints.append("brief")
    if params["metaphor"] > .5:
        hints.append("compare")
    if params["caution"] > params["initiative"]:
        hints.append("check")
    elif params["initiative"] > .55:
        hints.append("invite")
    dominant = max(emotions, key=emotions.get)
    if emotions[dominant] >= .05:
        if dominant in ("sad", "fear", "love"):
            return "gentle", hints
        if dominant == "angry":
            return "plain", hints
    if params["empathy"] > params["initiative"]:
        return "gentle", hints
    if params["initiative"] > params["caution"]:
        return "focus", hints
    return None, hints


def start_for_owner(mind_engine, style_params, budget, *, network_scope=nullcontext, pairing=None):
    """Called explicitly by the local owner runtime with its existing model module.

    style_params is guard.persona.style_params. The engine is read on each
    friendly answer so changes take effect without persisting another profile.
    """
    if os.environ.get("ZHIZHANG_VERIFIED") != "1":
        return None
    host = os.environ.get("ZHIZHANG_HOST", "127.0.0.1")
    if host != "127.0.0.1":
        check(pairing is not None and any(ipaddress.IPv4Address(host) in ipaddress.IPv4Network(net)
                                         for net in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")))
    check(budget.HOST == "api.deepseek.com" and budget.MODEL == "deepseek-v4-pro")
    check(budget.DB.is_file() and (budget.LIMIT is None or budget.used() < budget.LIMIT))

    def config():
        return "https://" + budget.HOST, budget.credential(), budget.MODEL

    expression = ExpressionSource(lambda: expression_snapshot(mind_engine.state, style_params))
    return start_if_verified(config, budget=budget, network_scope=network_scope, expression=expression, pairing=pairing)
