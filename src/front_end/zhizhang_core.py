"""Opt-in bridge for the single-owner text core. No chat/graph/memory hooks."""
import ipaddress
import hashlib
import hmac
import math
import os
import secrets
import sqlite3
import threading
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from contextlib import nullcontext

from zhizhang_service import ExpressionSource, PhonePairing, check, start_if_verified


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

class DeviceAccess:
    """One trusted phone. The hidden launcher publishes a local, single-use code."""

    def __init__(self, directory, name):
        self.name = name
        self.directory = directory
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        self._token = directory / "device.token"
        self._code = directory / "pairing.txt"
        self._lock = threading.Lock()

    def fingerprint(self):
        try:
            return self._token.read_text(encoding="ascii")
        except FileNotFoundError:
            return ""

    def publish_code(self):
        if self.fingerprint():
            return
        code = f"{secrets.randbelow(100000000):08d}"
        self._pair = PhonePairing(code)
        self._code.write_text(code, encoding="ascii")

    def redeem(self, code):
        with self._lock:
            if self.fingerprint() or not self._pair.redeem(code):
                return None
            token = secrets.token_urlsafe(32)
            self._code.unlink(missing_ok=True)
            with self._token.open("x", encoding="ascii") as file:
                file.write(hashlib.sha256(token.encode()).hexdigest())
            return token

    def accepts(self, token):
        return hmac.compare_digest(self.fingerprint(), hashlib.sha256(token.encode()).hexdigest())

    def revoke(self, token):
        with self._lock:
            check(self.accepts(token))
            self._token.unlink()
            self.publish_code()


class TeamBudget:
    """Weighted token units, independent of provider pricing."""

    team = True

    def __init__(self, directory):
        self.db = directory / "usage.sqlite"
        self.limit = int(os.environ.get("ZHIZHANG_DAILY_UNITS", "0"))
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS usage(
                id INTEGER PRIMARY KEY, day TEXT DEFAULT CURRENT_DATE, units INTEGER)""")

    def reserve(self, ceiling):
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            used = db.execute("SELECT coalesce(sum(units),0) FROM usage WHERE day=CURRENT_DATE").fetchone()[0]
            check(ceiling > 0 and (not self.limit or used + ceiling <= self.limit))
            return db.execute("INSERT INTO usage(units) VALUES(?)", (ceiling,)).lastrowid

    def settle(self, row, usage):
        i, o = usage.get("prompt_tokens"), usage.get("completion_tokens")
        if type(i) is int and type(o) is int and i > 0 and o >= 0:
            with closing(sqlite3.connect(self.db)) as db, db:
                db.execute("UPDATE usage SET units=? WHERE id=?", (9*i + 27*o, row))


def start_team(config, state, directory, name="小满"):
    if os.environ.get("ZHIZHANG_VERIFIED") != "1":
        return None
    from astrbot_plugin_shihai_guard.guard.persona import style_params

    def expression():
        snapshot = state()
        inputs = SimpleNamespace(psi=snapshot["psi"], e=snapshot["e"])
        return expression_snapshot(inputs, style_params)

    host = os.environ.get("ZHIZHANG_HOST", "127.0.0.1")
    check(ipaddress.IPv4Address(host).is_private and host != "0.0.0.0")
    devices = DeviceAccess(Path(directory), name)
    budget = TeamBudget(devices.directory)
    return start_if_verified(config, expression=ExpressionSource(expression), budget=budget, devices=devices)
