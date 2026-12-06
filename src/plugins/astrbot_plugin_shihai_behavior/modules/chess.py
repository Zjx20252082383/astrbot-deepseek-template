# -*- coding: utf-8 -*-
"""中国象棋：规则引擎 + 中文谱着互转 + Pikafish(UCI) 适配 + 内置兜底。

为什么 LLM 不下棋（2026-11-25 鑫鑫定）：
    大模型算棋又贵又臭——一步要烧几百 token 思考，还常走出非法着法。
    棋规、算度全部留在本地；LLM 只负责把引擎的着法翻译成人话 + 说垃圾话。
    一次交互进上下文的只有：用户着法（~10 token）+ 引擎回的 JSON（~60 token）。

坐标系（与 Pikafish / UCCI 一致）：
    file a-i = 0-8（左→右，红方视角的棋盘横向），rank 0-9。
    rank 0 = 红方底线，rank 9 = 黑方底线；FEN 文本第 k 行对应 rank 9-k。
    路号：红方路号 = 9 - file（红 1 路 = file i），黑方路号 = file + 1（黑 1 路 = file a）。
    进退：红方进 = rank+1（朝黑方），黑方进 = rank-1（朝红方）。

中文谱着（炮二平五 / 马8进7 / 前炮退二）：
    直线子（车炮兵卒帅将）进/退后跟的数字 = 走的步数；平后跟目标路号。
    斜行子（马相象仕士）进/退后跟的数字 = 目标路号。
    同列同种两子用 前/后 区分（前 = 更靠近敌方）。
"""
from __future__ import annotations

import json
import random
import re
import subprocess
import time
from pathlib import Path

try:  # 在 AstrBot 里用它的 logger；手机棋盘那个服务进程没有 astrbot，退回标准 logging
    from astrbot.api import logger
except Exception:  # noqa: BLE001
    import logging
    logger = logging.getLogger("shihai.chess")

# 仓库根：先认「config/ 与 .gitignore 同时存在」这一层（目录重构后依然稳），
# 再退回老办法找 scripts/douyin_post，最后才按父目录层数硬猜。
def _find_proj() -> Path:
    for _p in Path(__file__).resolve().parents:
        if (_p / "config").is_dir() and (_p / ".gitignore").exists():
            return _p
    for _p in Path(__file__).resolve().parents:
        if (_p / "ops" / "douyin_post").is_dir() or (_p / "scripts" / "douyin_post").is_dir():
            return _p
    return Path(__file__).resolve().parents[4]


PROJ = _find_proj()


def _pika_dir() -> Path:
    """引擎目录：新布局 deps/pikafish，老布局 engines/pikafish，谁在就用谁。"""
    for _d in (PROJ / "deps" / "pikafish", PROJ / "engines" / "pikafish"):
        if _d.is_dir():
            return _d
    return PROJ / "engines" / "pikafish"


ENGINE_DIR = _pika_dir()
ENGINE_EXE = ENGINE_DIR / "Pikafish-Windows-x86-64-universal.exe"
STATE_FILE = PROJ / "data" / "plugin_data" / "shihai" / "chess_state.json"

START_FEN = "rnbakabnr/9/1c5c1/p1p1p1p1p/9/9/P1P1P1P1P/1C5C1/9/RNBAKABNR w"

FILES = "abcdefghi"
CN_NUM = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
NUM_CN = {v: k for k, v in CN_NUM.items()}

# 棋子字符 → 中文名。大写红方、小写黑方。
NAME_R = {"K": "帅", "A": "仕", "B": "相", "N": "马", "R": "车", "C": "炮", "P": "兵"}
NAME_B = {"k": "将", "a": "士", "b": "象", "n": "马", "r": "车", "c": "炮", "p": "卒"}
# 谱着里的棋子字。颜色锁死的字直接定字符；共字（马车炮）按行动方定色。
LOCK_PIECE = {"帅": "K", "将": "k", "仕": "A", "相": "B", "兵": "P",
              "士": "a", "象": "b", "卒": "p"}
SHARED_PIECE = {"马": "N", "车": "R", "炮": "C", "砲": "C"}
# 斜行子：进退数字按目标路号解析；直线子：按步数解析。
DIAGONAL = set("ABabNN")

MOVE_RE = re.compile(
    r"^(前|后)?([帅将仕士相象马车炮砲兵卒])"
    r"([一二三四五六七八九1-9])(进|退|平)([一二三四五六七八九1-9])?$")

# 内部棋盘：board[rank][file]，rank 0 红底。'.' 空。
def board_from_fen(fen: str) -> list[list[str]]:
    rows = fen.split()[0].split("/")
    if len(rows) != 10:
        raise ValueError(f"FEN 行数不对: {len(rows)}")
    board = [["."] * 9 for _ in range(10)]
    for k, row in enumerate(rows):
        rank = 9 - k
        f = 0
        for ch in row:
            if ch.isdigit():
                f += int(ch)
            else:
                if f > 8:
                    raise ValueError(f"FEN 第 {k} 行溢出")
                board[rank][f] = ch
                f += 1
        if f != 9:
            raise ValueError(f"FEN 第 {k} 行列数不对: {f}")
    return board


def board_to_fen(board: list[list[str]], side: str = "w") -> str:
    rows = []
    for rank in range(9, -1, -1):
        row, gap = "", 0
        for f in range(9):
            p = board[rank][f]
            if p == ".":
                gap += 1
            else:
                if gap:
                    row += str(gap)
                    gap = 0
                row += p
        if gap:
            row += str(gap)
        rows.append(row)
    # 行动方字段必须带上：Pikafish 对没有 w/b 的 fen 直接解析失败退出
    return "/".join(rows) + f" {side}"


def side_of(piece: str) -> str:
    return "w" if piece.isupper() else "b"


# ---------- 着法生成（伪合法） ----------

def _palace(r: int, f: int) -> bool:
    """九宫：file 3-5，rank 0-2（红）或 7-9（黑）"""
    return 3 <= f <= 5 and (0 <= r <= 2 or 7 <= r <= 9)


def _own_half(r: int, side: str) -> bool:
    return r <= 4 if side == "w" else r >= 5


KNIGHT_LEG = ((1, 2, 0, 1), (-1, 2, 0, 1), (1, -2, 0, -1), (-1, -2, 0, -1),
              (2, 1, 1, 0), (2, -1, 1, 0), (-2, 1, -1, 0), (-2, -1, -1, 0))
# (df, dr, 腿df, 腿dr)

ELEPHANT = ((2, 2, 1, 1), (2, -2, 1, -1), (-2, 2, -1, 1), (-2, -2, -1, -1))

ADVISOR = ((1, 1), (1, -1), (-1, 1), (-1, -1))
KING_STEP = ((0, 1), (0, -1), (1, 0), (-1, 0))


def gen_moves(board: list[list[str]], side: str) -> list[tuple[int, int, int, int]]:
    """伪合法着法 (f0, r0, f1, r1)。不滤送将，不滤对脸——legal_moves 里滤。"""
    out: list[tuple[int, int, int, int]] = []
    for r in range(10):
        for f in range(9):
            p = board[r][f]
            if p == "." or side_of(p) != side:
                continue
            u = p.upper()
            if u == "R" or u == "K":  # 车（帅将直线一步）
                for df, dr in KING_STEP:
                    nf, nr = f + df, r + dr
                    while 0 <= nf <= 8 and 0 <= nr <= 9:
                        t = board[nr][nf]
                        if t == ".":
                            out.append((f, r, nf, nr))
                        else:
                            if side_of(t) != side:
                                out.append((f, r, nf, nr))
                            break
                        if u == "K":
                            break
                        nf, nr = nf + df, nr + dr
            elif u == "C":
                for df, dr in KING_STEP:
                    nf, nr = f + df, r + dr
                    jumped = False
                    while 0 <= nf <= 8 and 0 <= nr <= 9:
                        t = board[nr][nf]
                        if not jumped:
                            if t == ".":
                                out.append((f, r, nf, nr))
                            else:
                                jumped = True
                        elif t != ".":
                            if side_of(t) != side:
                                out.append((f, r, nf, nr))
                            break
                        nf, nr = nf + df, nr + dr
            elif u == "N":
                for df, dr, lf, lr in KNIGHT_LEG:
                    nf, nr = f + df, r + dr
                    leg = board[r + lr][f + lf] if (
                        0 <= f + lf <= 8 and 0 <= r + lr <= 9) else "X"
                    if leg != ".":
                        continue
                    if 0 <= nf <= 8 and 0 <= nr <= 9:
                        t = board[nr][nf]
                        if t == "." or side_of(t) != side:
                            out.append((f, r, nf, nr))
            elif u == "B":
                for df, dr, ef, er in ELEPHANT:
                    nf, nr = f + df, r + dr
                    if not (0 <= nf <= 8 and 0 <= nr <= 9):
                        continue
                    if not _own_half(nr, side):
                        continue
                    if board[r + er][f + ef] != ".":
                        continue
                    t = board[nr][nf]
                    if t == "." or side_of(t) != side:
                        out.append((f, r, nf, nr))
            elif u == "A":
                for df, dr in ADVISOR:
                    nf, nr = f + df, r + dr
                    if _palace(nr, nf):
                        t = board[nr][nf]
                        if t == "." or side_of(t) != side:
                            out.append((f, r, nf, nr))
            elif u == "P":
                fwd = 1 if side == "w" else -1
                crossed = (r >= 5) if side == "w" else (r <= 4)
                nr = r + fwd
                if 0 <= nr <= 9:
                    t = board[nr][f]
                    if t == "." or side_of(t) != side:
                        out.append((f, r, f, nr))
                if crossed:
                    for df in (1, -1):
                        nf = f + df
                        if 0 <= nf <= 8:
                            t = board[r][nf]
                            if t == "." or side_of(t) != side:
                                out.append((f, r, nf, r))
    return out


def _find_king(board: list[list[str]], side: str) -> tuple[int, int] | None:
    k = "K" if side == "w" else "k"
    for r in range(10):
        for f in range(9):
            if board[r][f] == k:
                return f, r
    return None


def in_check(board: list[list[str]], side: str) -> bool:
    """side 一方的将/帅是否被攻击（含将帅照面）。"""
    me = _find_king(board, side)
    if me is None:
        return True   # 没王就是被吃光了
    kf, kr = me
    opp = "b" if side == "w" else "w"
    for f0, r0, f1, r1 in gen_moves(board, opp):
        if (f1, r1) == (kf, kr):
            return True
    # 将帅照面：同列中间无子
    foe = _find_king(board, opp)
    if foe and foe[0] == kf:
        lo, hi = sorted((kr, foe[1]))
        if all(board[r][kf] == "." for r in range(lo + 1, hi)):
            return True
    return False


def apply_move(board: list[list[str]], mv: tuple[int, int, int, int]) -> list[list[str]]:
    nb = [row[:] for row in board]
    f0, r0, f1, r1 = mv
    nb[r1][f1] = nb[r0][f0]
    nb[r0][f0] = "."
    return nb


def legal_moves(board: list[list[str]], side: str) -> list[tuple[int, int, int, int]]:
    out = []
    for mv in gen_moves(board, side):
        nb = apply_move(board, mv)
        if not in_check(nb, side):
            out.append(mv)
    return out


def coord_move(text: str) -> tuple[int, int, int, int] | None:
    """'h2e2' → (7,2,4,2)；非法返回 None。"""
    t = text.strip().lower()
    if len(t) != 4 or t[0] not in FILES or t[2] not in FILES:
        return None
    try:
        return FILES.index(t[0]), int(t[1]), FILES.index(t[2]), int(t[3])
    except (ValueError, IndexError):
        return None


# ---------- 中文谱着 ----------

def _num(s: str) -> int:
    return CN_NUM.get(s) or (int(s) if s.isdigit() else 0)


def _col_of_file_no(n: int, side: str) -> int:
    """路号 → file。红：file = 9-n；黑：file = n-1。"""
    return (9 - n) if side == "w" else (n - 1)


def _file_no_of_col(f: int, side: str) -> int:
    return (9 - f) if side == "w" else (f + 1)


def parse_cn_move(board: list[list[str]], side: str, text: str):
    """中文谱着 / 坐标 → ((f0,r0,f1,r1), 错误信息)。

    返回 (move, "") 成功；(None, 原因) 失败。颜色以当前行动方为准，
    但兵/卒、帅/将这类颜色锁死的字用来交叉校验。
    """
    t = re.sub(r"[\s，,。]", "", str(text))
    m = coord_move(t)
    if m:
        ok = m in legal_moves(board, side)
        return (m, "") if ok else (None, f"{t} 不是{'红' if side == 'w' else '黑'}方此刻的合法着法")

    mat = MOVE_RE.match(t)
    if not mat:
        return None, "看不懂谱着，要像「炮二平五」「马8进7」「前炮退二」这样"
    front, piece_ch, file_ch, op, num_ch = mat.groups()

    if piece_ch in LOCK_PIECE:
        pc = LOCK_PIECE[piece_ch]
    else:
        pc = SHARED_PIECE.get(piece_ch)
        if pc is None:
            return None, f"不认识棋子「{piece_ch}」"
        if side == "b":
            pc = pc.lower()
    is_red_piece = pc.isupper()
    if side == "w" and not is_red_piece:
        return None, f"「{piece_ch}」是黑方棋子，现在轮红方"
    if side == "b" and is_red_piece:
        return None, f"「{piece_ch}」是红方棋子，现在轮黑方"

    n = _num(file_ch)
    if not 1 <= n <= 9:
        return None, "路号得是 1-9"
    f0 = _col_of_file_no(n, side)

    # 找源格：该种棋子在这一路的所有位置
    cands = [(f0, r) for r in range(10) if board[r][f0] == pc]
    if not cands:
        return None, f"这条路上没有{piece_ch}（{side}方）"
    if len(cands) > 1:
        if front:
            # 前 = 更靠近敌方：红 rank 大，黑 rank 小
            cands.sort(key=lambda fr: fr[1], reverse=(side == "w"))
            f0, r0 = cands[0] if front == "前" else cands[-1]
        else:
            names = "、".join(
                f"{'前' if (i == 0) == (side == 'w') else '后'}{piece_ch}"
                for i, _ in enumerate(sorted(
                    cands, key=lambda fr: fr[1], reverse=(side == "w"))))
            return None, f"这条路上有两只{piece_ch}，要说清是{names}"
    else:
        if front:
            return None, f"这条路上只有一只{piece_ch}，不用加「{front}」"
        f0, r0 = cands[0]

    if not op or not num_ch:
        return None, "缺进/退/平或数字"
    k = _num(num_ch)
    if op == "平":
        if not 1 <= k <= 9:
            return None, "平的目标路号得是 1-9"
        f1 = _col_of_file_no(k, side)
        r1 = r0
    else:
        fwd = 1 if (side == "w") == (op == "进") else -1
        if pc.upper() in DIAGONAL:
            # 目标路号。步长由棋子几何决定：马 |dc|1→|dr|2、|dc|2→|dr|1；
            # 象田字 |dr|=|dc|=2；仕斜一格 |dr|=|dc|=1。方向（进/退）由 fwd 给出。
            f1 = _col_of_file_no(k, side)
            dc = f1 - f0
            step = {"N": {1: 2, 2: 1}, "B": {2: 2}, "A": {1: 1}}.get(
                pc.upper(), {}).get(abs(dc))
            if step is None:
                return None, f"{piece_ch}{op}{num_ch} 的路号对不上它的走法"
            r1 = r0 + step * fwd
        else:
            # 直线子：数字是步数
            r1 = r0 + fwd * k
            f1 = f0
    if not (0 <= f1 <= 8 and 0 <= r1 <= 9):
        return None, "着出盘了"
    mv = (f0, r0, f1, r1)
    if mv not in legal_moves(board, side):
        return None, f"「{t}」不是合法着法（{piece_ch}走不到那儿，或会被将军）"
    return mv, ""


def fmt_cn_move(board: list[list[str]], side: str,
                mv: tuple[int, int, int, int]) -> str:
    """坐标着法 → 标准谱着（在走之前的位置上命名）。"""
    f0, r0, f1, r1 = mv
    pc = board[r0][f0]
    name = NAME_R[pc.upper()] if pc.isupper() else NAME_B[pc]
    fno0 = _file_no_of_col(f0, side)

    same = [r for r in range(10)
            if r != r0 and board[r][f0] == pc and side_of(board[r][f0]) == side]
    prefix = ""
    if same:
        forward = (r0 > max(same)) if side == "w" else (r0 < min(same))
        prefix = "前" if forward else "后"

    if r1 == r0:
        op = "平"
        fno1 = _file_no_of_col(f1, side)
        return (f"{prefix}{name}{NUM_CN[fno0] if side == 'w' else fno0}"
                f"平{NUM_CN[fno1] if side == 'w' else fno1}")
    op = "进" if (r1 > r0) == (side == "w") else "退"
    if pc.upper() in DIAGONAL:
        # 斜行子：进退数字 = 目标路号
        tail = NUM_CN[_file_no_of_col(f1, side)] if side == "w" \
            else str(_file_no_of_col(f1, side))
    else:
        tail = NUM_CN[abs(r1 - r0)] if side == "w" else str(abs(r1 - r0))
    return f"{prefix}{name}{NUM_CN[fno0] if side == 'w' else fno0}{op}{tail}"


def render_board(board: list[list[str]]) -> str:
    """紧凑文本棋盘。黑在上（顶标黑方路号），红在下（底标红方路号）。"""
    def cn(piece: str) -> str:
        return "." if piece == "." else (
            NAME_R.get(piece.upper(), "?") if piece.isupper()
            else NAME_B.get(piece, "?"))
    lines = ["黑方 １２３４５６７８９"]
    for rank in range(9, -1, -1):
        row = "".join(cn(board[rank][f]) for f in range(9))
        lines.append(f"  {row}")
    lines.append("红方 ９８７６５４３２１")
    return "\n".join(lines)


# ---------- Pikafish（UCI） ----------

class Pikafish:
    """常驻引擎子进程。挂了自动重起一次，再挂就抛给调用方走兜底。"""

    def __init__(self, movetime_ms: int = 500):
        self.movetime = movetime_ms
        self.proc: subprocess.Popen | None = None

    def _spawn(self) -> None:
        self.proc = subprocess.Popen(
            [str(ENGINE_EXE)], cwd=str(ENGINE_DIR),
            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, text=True, encoding="utf-8",
            errors="replace", bufsize=1)
        self._send("uci")
        self._wait("uciok", 15)
        self._send("setoption name Threads value 1")
        self._send("setoption name Hash value 64")
        self._send("isready")
        self._wait("readyok", 15)

    def _send(self, cmd: str) -> None:
        if not self.proc or self.proc.poll() is not None:
            self._spawn()
        assert self.proc and self.proc.stdin
        self.proc.stdin.write(cmd + "\n")
        self.proc.stdin.flush()

    def _wait(self, token: str, timeout: float) -> None:
        assert self.proc and self.proc.stdout
        deadline = time.time() + timeout
        while time.time() < deadline:
            line = self.proc.stdout.readline()
            if not line:
                raise RuntimeError("引擎流断了")
            if line.startswith(token):
                return
        raise RuntimeError(f"等 {token} 超时")

    def best_move(self, fen: str) -> str:
        """返回 'h2e2' 形式；无着可走返回 ''。"""
        for attempt in (1, 2):
            try:
                self._send(f"position fen {fen}")
                self._send(f"go movetime {self.movetime}")
                assert self.proc and self.proc.stdout
                deadline = time.time() + (self.movetime / 1000.0) + 20
                while time.time() < deadline:
                    line = self.proc.stdout.readline()
                    if not line:
                        raise RuntimeError("引擎流断了（进程已退出）")
                    if line.startswith("bestmove"):
                        tok = line.split()[1]
                        return "" if tok in ("(none)", "NULL") else tok
                raise RuntimeError("等 bestmove 超时")
            except Exception:
                if attempt == 2:
                    raise
                try:
                    if self.proc:
                        self.proc.kill()
                except Exception:
                    pass
                self.proc = None
        return ""

    def close(self) -> None:
        if self.proc and self.proc.poll() is None:
            try:
                self._send("quit")
                self.proc.wait(timeout=5)
            except Exception:
                try:
                    self.proc.kill()
                except Exception:
                    pass
        self.proc = None


_ENGINE: Pikafish | None = None


def _engine() -> Pikafish:
    global _ENGINE
    if _ENGINE is None:
        _ENGINE = Pikafish()
    return _ENGINE


def shutdown_engine() -> None:
    global _ENGINE
    if _ENGINE is not None:
        _ENGINE.close()
        _ENGINE = None


# ---------- 兜底引擎：贪吃 + 防白给 ----------

VAL = {"K": 10000, "R": 900, "C": 450, "N": 400, "B": 200, "A": 200, "P": 100}


def _greedy_move(board: list[list[str]], side: str):
    moves = legal_moves(board, side)
    if not moves:
        return None
    opp = "b" if side == "w" else "w"

    def score(mv):
        f0, r0, f1, r1 = mv
        gain = VAL.get(board[r1][f1].upper(), 0)
        nb = apply_move(board, mv)
        # 走过去会不会立刻被吃回来（粗估：对方伪合法能吃到就扣一半价值）
        risk = 0
        piece = board[r0][f0]
        for of0, or0, of1, or1 in gen_moves(nb, opp):
            if (of1, or1) == (f1, r1):
                risk = VAL.get(piece.upper(), 0) // 2
                break
        # 走完自己被将军更扣
        if in_check(nb, side):
            risk += VAL["K"] // 4
        return gain - risk + random.uniform(0, 8)

    return max(moves, key=score)


# ---------- 对局状态 ----------

class ChessGame:
    """单例对局。状态落盘，重启不丢。"""

    def __init__(self):
        self.board = board_from_fen(START_FEN)
        self.turn = "w"          # w=红(用户默认执红先手)
        self.history: list[dict] = []
        self.status = "playing"  # playing / over
        self.winner = ""
        self.engine_name = ""
        self._stamp = 0           # 上次读写时 state 文件的 mtime_ns
        self._load()

    # ----- 持久化 -----

    @staticmethod
    def _file_stamp() -> int:
        try:
            return STATE_FILE.stat().st_mtime_ns
        except Exception:  # noqa: BLE001
            return 0

    def _sync(self) -> None:
        """别的进程（手机棋盘服务）可能改过同一个存档，动之前先看一眼。"""
        st = self._file_stamp()
        if st and st != self._stamp:
            self._load()

    def _load(self) -> None:
        try:
            st = json.loads(STATE_FILE.read_text(encoding="utf-8"))
            self.board = board_from_fen(st.get("fen") or START_FEN)
            self.turn = st.get("turn") or "w"
            self.history = st.get("history") or []
            self.status = st.get("status") or "playing"
            self.winner = st.get("winner") or ""
        except Exception:
            pass  # 没有存档就按新局走
        self._stamp = self._file_stamp()

    def _save(self) -> None:
        try:
            STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
            TMP = STATE_FILE.with_suffix(".json.tmp")
            TMP.write_text(json.dumps({
                "fen": board_to_fen(self.board, self.turn),
                "turn": self.turn,
                "history": self.history[-200:],
                "status": self.status,
                "winner": self.winner,
            }, ensure_ascii=False, indent=1), encoding="utf-8")
            TMP.replace(STATE_FILE)
            self._stamp = self._file_stamp()
        except Exception as e:  # noqa: BLE001 - 存档失败不断局
            logger.warning("[chess] 状态写入失败: %s", e)

    # ----- 对局 -----

    def new_game(self, user_side: str = "w") -> dict:
        self._sync()
        self.board = board_from_fen(START_FEN)
        self.turn = "w"   # 中国象棋红先；若用户执黑，引擎先替红走
        self.history = []
        self.status = "playing"
        self.winner = ""
        self._save()
        if user_side == "b":
            first = self._engine_reply()
            if first.get("ok"):
                return first
        return {"ok": True, "note": "新局开了，红先。你先走。",
                "board": render_board(self.board), "status": "playing"}

    def _engine_reply(self) -> dict:
        """轮到引擎（黑方）走一步。"""
        fen = board_to_fen(self.board, "b")
        move_txt, via = "", ""
        try:
            tok = _engine().best_move(fen)
            if tok:
                mv = coord_move(tok)
                if mv and mv in legal_moves(self.board, "b"):
                    move_txt = fmt_cn_move(self.board, "b", mv)
                    self.board = apply_move(self.board, mv)
                    self.history.append(
                        {"side": "b", "text": move_txt, "coord": tok})
                    via = "pikafish"
        except Exception:
            via = ""
        if not via:
            mv = _greedy_move(self.board, "b")
            if mv is None:
                self.status, self.winner = "over", "w"
                self._save()
                return {"ok": True, "engine_move": "", "fen": board_to_fen(self.board, "w"),
                        "board": render_board(self.board), "status": "over",
                        "result": "黑方无着可走，红方胜"}
            move_txt = fmt_cn_move(self.board, "b", mv)
            self.board = apply_move(self.board, mv)
            self.history.append(
                {"side": "b", "text": move_txt,
                 "coord": FILES[mv[0]] + str(mv[1]) + FILES[mv[2]] + str(mv[3])})
            via = "fallback"
        self.turn = "w"
        self._save()

        # 走完看红方还有没有着（将死/困毙）
        if not legal_moves(self.board, "w"):
            self.status, self.winner = "over", "b"
            self._save()
            return {"ok": True, "engine_move": move_txt, "engine": via,
                    "board": render_board(self.board), "status": "over",
                    "result": "红方无子可动，黑方胜"}
        return {"ok": True, "engine_move": move_txt, "engine": via,
                "board": render_board(self.board), "status": "playing"}

    def play(self, text: str) -> dict:
        """用户走一步（中文谱着或坐标），引擎回一步。全程本地，0 云 token。"""
        self._sync()
        if self.status == "over":
            return {"ok": False, "error": "这局已经结束了，想再来调用 chess_new 开新局",
                    "board": render_board(self.board)}
        if self.turn != "w":
            # 引擎该走的没走完（罕见），先补走
            r = self._engine_reply()
            if r.get("status") == "over":
                return r
        mv, err = parse_cn_move(self.board, "w", text)
        if mv is None:
            return {"ok": False, "error": err, "board": render_board(self.board),
                    "status": self.status}
        user_text = fmt_cn_move(self.board, "w", mv)
        self.board = apply_move(self.board, mv)
        self.history.append({"side": "w", "text": user_text,
                             "coord": FILES[mv[0]] + str(mv[1])
                                      + FILES[mv[2]] + str(mv[3])})
        self.turn = "b"
        self._save()

        if not legal_moves(self.board, "b"):
            self.status, self.winner = "over", "w"
            self._save()
            return {"ok": True, "user_move": user_text, "engine_move": "",
                    "board": render_board(self.board), "status": "over",
                    "result": "黑方无子可动，红方胜！"}
        r = self._engine_reply()
        r["user_move"] = user_text
        return r

    def describe(self) -> dict:
        self._sync()
        recent = self.history[-12:]
        return {"fen": board_to_fen(self.board, self.turn), "board": render_board(self.board),
                "turn": "红方(你)" if self.turn == "w" else "黑方(引擎)",
                "status": self.status, "winner": self.winner,
                "recent": [f"{'红' if h['side'] == 'w' else '黑'}: {h['text']}"
                           for h in recent]}


_GAME: ChessGame | None = None


def game() -> ChessGame:
    global _GAME
    if _GAME is None:
        _GAME = ChessGame()
    return _GAME
