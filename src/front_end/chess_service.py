# -*- coding: utf-8 -*-
"""手机棋局的服务层：把 chess.py 那套规则引擎包成「界面读得懂的状态」。

    棋规、算度、中文谱着全在 modules/chess.py，界面不该再算一次。
    serve.py 这个进程直接 import 同一个 chess.py，和 AstrBot 共用一份存档
    data/plugin_data/shihai/chess_state.json —— 手机上走一步，QQ 里问她也看得见。

界面契约（全部 rank/file 坐标，rank 0 = 红方底线）：
    GET /api/chess/state → {board, turn, legal, game_status, history, ...}
    POST /api/chess/move {from:[r,f], to:[r,f]} 或 {cn:"炮二平五"} 或 {coord:"a0a1"}
    POST /api/chess/new → 重开一局
"""
from __future__ import annotations

import importlib.util
import json
import threading
import time
from pathlib import Path

_LOCK = threading.RLock()
_CORE = None
_LOAD_ERR = ""

PLUGIN_DIR_NAME = "astrbot_plugin_shihai_behavior"
# 重构前后两处地方都认：src/plugins（新）与 data/plugins（旧）
_CORE_CANDIDATES = (
    ("src", "plugins", PLUGIN_DIR_NAME, "modules", "chess.py"),
    ("data", "plugins", PLUGIN_DIR_NAME, "modules", "chess.py"),
)


def repo_root() -> Path:
    here = Path(__file__).resolve().parent
    for p in [here, *here.parents]:
        if (p / "config").is_dir() and (p / ".gitignore").exists():
            return p
    return here.parent


def core():
    """加载 chess.py；失败就抛，让接口老老实实报错而不是假装能下。
"""
    global _CORE, _LOAD_ERR
    with _LOCK:
        if _CORE is not None:
            return _CORE
        root = repo_root()
        path = None
        for rel in _CORE_CANDIDATES:
            cand = root.joinpath(*rel)
            if cand.exists():
                path = cand
                break
        if path is None:
            _LOAD_ERR = f"在 {root} 下没找到 chess.py"
            raise RuntimeError(_LOAD_ERR)
        spec = importlib.util.spec_from_file_location("shihai_chess_svc", str(path))
        if spec is None or spec.loader is None:
            _LOAD_ERR = f"加载不了 {path}"
            raise RuntimeError(_LOAD_ERR)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        _CORE = mod
        _LOAD_ERR = ""
        return _CORE


def _say(text: str) -> str:
    return text.strip()


# ---------- 她说的话：本地拼，不烧 token ----------

_CAP_LINES = ("吃掉你一个{name}，我可没手软。", "{name}归我了，谢啦。",
              "这个{name}我收下了。")
_CHECK_LINES = ("将军，想想怎么应。", "将你一军，别慌。")
_QUIET_LINES = ("我走{cn}，轮到你了。", "嗯……{cn}。你接着来。",
                "先走{cn}，稳一手。")


def _her_lines(res: dict, captured: str, cn: str, is_check: bool) -> str:
    import random

    if res.get("status") == "over":
        winner = res.get("winner") or ""
        result = res.get("result") or ""
        if winner == "w" or "红方胜" in result:
            return _say("这局你赢了，我认输。要不要再来一盘？")
        if winner == "b" or "黑方胜" in result:
            return _say("这局我赢了，你那几个子不该那么摆。")
        return _say(result or "这局结束了。")
    if captured:
        return _say(random.choice(_CAP_LINES).format(name=captured))
    if is_check:
        return _say(random.choice(_CHECK_LINES))
    if cn:
        return _say(random.choice(_QUIET_LINES).format(cn=cn))
    return ""


def _captured_red(core_mod, before, after) -> str:
    """这轮下来红方少了哪个子（引擎吃掉的），没有就空串。
"""
    counts_before: dict[str, int] = {}
    counts_after: dict[str, int] = {}
    for board, counts in ((before, counts_before), (after, counts_after)):
        for row in board:
            for ch in row:
                if ch and ch != "." and ch.isupper():
                    counts[ch] = counts.get(ch, 0) + 1
    for ch, n in counts_before.items():
        if counts_after.get(ch, 0) < n:
            return _piece_cn(core_mod, ch)
    return ""


def _piece_cn(core_mod, ch: str) -> str:
    if not ch or ch == ".":
        return ""
    if ch.isupper():
        return core_mod.NAME_R.get(ch.upper(), "")
    return core_mod.NAME_B.get(ch, "")


def _state(g, core_mod, say: str = "") -> dict:
    board = [list(row) for row in g.board]
    legal = []
    check = False
    if g.status == "playing" and g.turn == "w":
        # chess.py 内部着法是 (file0, rank0, file1, rank1)，本接口统一换成
        # [rank0, file0, rank1, file1] —— 界面按「第几行第几列」思考更顺。
        legal = [[mv[1], mv[0], mv[3], mv[2]] for mv in core_mod.legal_moves(g.board, "w")]
        check = core_mod.in_check(g.board, "w")
    return {
        "status": "ok",
        "board": board,
        "turn": g.turn,
        "my_side": "w",                 # 手机端固定执红，象棋红先
        "game_status": g.status,
        "winner": g.winner,
        "fen": core_mod.board_to_fen(g.board, g.turn),
        "history": [dict(h) for h in g.history[-40:]],
        "legal": legal,
        "check": check,
        "say": say,
        "has_engine": bool(getattr(core_mod, "ENGINE_EXE", None) and core_mod.ENGINE_EXE.exists()),
    }


# ---------- 对外三个动作 ----------

# ---------- 棋局记忆：一盘下完就留一行，别让「今早才下过」第二天就没了 ----------
# 她既不知道上次谁赢，也没有任何可去处检索的记录。
# 现在每局结束追加一行 JSONL（只记结果、手数、末局面），重开时把上一局
# 说回给她听，跨天也还在。

def journal_path() -> Path:
    return repo_root() / "data" / "plugin_data" / "shihai" / "chess_games.jsonl"


def _last_game() -> dict | None:
    try:
        p = journal_path()
        if not p.exists():
            return None
        lines = [ln for ln in p.read_text(encoding="utf-8").splitlines() if ln.strip()]
        if not lines:
            return None
        return json.loads(lines[-1])
    except Exception:  # noqa: BLE001
        return None


def _record_game(core_mod, g, res: dict) -> None:
    """一局结束记一行。同一盘被重复点到（比如又点了「再来一盘」之前的刷新）只记一次。
"""
    try:
        p = journal_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        fen = core_mod.board_to_fen(g.board, g.turn)
        prev = _last_game()
        if prev and prev.get("fen") == fen and time.time() - float(prev.get("at") or 0) < 3600:
            return
        winner = getattr(g, "winner", "") or res.get("winner") or ""
        rec = {
            "at": round(time.time(), 1),
            "winner": winner,
            "result": res.get("result") or "",
            "moves": len(getattr(g, "history", [])),
            "fen": fen,
            "line": ("和鑫鑫下了一盘象棋，我赢了。" if winner == "b"
                     else "和鑫鑫下了一盘象棋，我输了。" if winner == "w"
                     else "和鑫鑫下了一盘象棋，和棋。"),
            # 他的着法也留一串，万一以后要复盘
            "moves_cn": [str(h.get("text") or "") for h in (getattr(g, "history", []) or [])][-60:],
        }
        with p.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except Exception as exc:  # noqa: BLE001
        print(f"[chess] 这盘没记下来：{exc}", flush=True)


def _prev_line() -> str:
    prev = _last_game()
    if not prev:
        return ""
    who = "我赢了" if prev.get("winner") == "b" else ("你赢了" if prev.get("winner") == "w" else "和棋")
    n = prev.get("moves") or 0
    return f"上回那盘{who}" + (f"，{n} 手" if n else "") + "。"


def snapshot() -> dict:
    with _LOCK:
        c = core()
        g = c.game()
        g._sync()
        return _state(g, c)


def _fail(g, core_mod, msg: str) -> dict:
    out = _state(g, core_mod)
    out["status"] = "error"
    out["message"] = msg
    return out


def new_game() -> dict:
    with _LOCK:
        c = core()
        g = c.game()
        res = g.new_game("w")
        prev = _prev_line()
        note = res.get("note") or "新局开了，红先。你先走。"
        return _state(g, c, say=(prev + note) if prev else note)


def move(payload: dict) -> dict:
    """一步棋：界面给的 from/to 优先，其次坐标、再次中文谱着。
"""
    with _LOCK:
        c = core()
        g = c.game()
        g._sync()

        if g.status == "over":
            return _fail(g, c, "这局已经结束了，点「再来一盘」开新局")

        text = ""
        mv = None
        try:
            if payload.get("from") and payload.get("to"):
                fr, to = payload["from"], payload["to"]
                # 界面传 [rank, file]；chess.py 要 (file, rank, file, rank)
                mv = (int(fr[1]), int(fr[0]), int(to[1]), int(to[0]))
            elif payload.get("coord"):
                mv = c.coord_move(str(payload["coord"]))
            elif payload.get("cn"):
                text = str(payload["cn"]).strip()
        except (TypeError, ValueError, IndexError):
            mv = None

        if mv is not None:
            if mv not in c.legal_moves(g.board, "w"):
                return _fail(g, c, "这步不合规矩")
            text = c.fmt_cn_move(g.board, "w", mv)
        if not text:
            return _fail(g, c, "没听懂这步棋")

        before = [list(row) for row in g.board]
        res = g.play(text)
        if not res.get("ok"):
            return _fail(g, c, res.get("error") or "走不了")

        # 引擎这轮把红方哪个子吃了？拿前后两张盘的材料差去认
        captured = _captured_red(c, before, g.board)
        engine_cn = res.get("engine_move") or ""
        is_check = g.status == "playing" and c.in_check(g.board, "w")

        say = _her_lines(res, captured, engine_cn, is_check)
        if getattr(g, "status", "") == "over":
            # 一局刚结束：落到棋局日志，下次开新局时她把上一局说出来
            _record_game(c, g, res)
        out = _state(g, c, say=say)
        out.update({"user_move": res.get("user_move") or text,
                    "engine_move": engine_cn,
                    "engine_via": res.get("engine") or "",
                    "result": res.get("result") or ""})
        return out
