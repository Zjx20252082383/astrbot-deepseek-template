# -*- coding: utf-8 -*-
"""
遥测录制（独立脚本，不依赖、不修改 AstrBot 插件本体）
每秒读一次 http://127.0.0.1:6191/api/state，把关键输入/输出参数追加到
assets/history.jsonl，供观测台「时间曲线」视图按多种时间刻度回放。

用法：  python 遥测录制.py    （建议用隐藏窗口后台运行）
"""
import json
import os
import time
import urllib.request
import urllib.error

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "assets", "history.jsonl")


def _read_token():
    """从 serve_config.json 取访问令牌，保持令牌只在一处维护。"""
    try:
        with open(os.path.join(HERE, "serve_config.json"), encoding="utf-8") as fh:
            return str(json.load(fh).get("token", ""))
    except (OSError, ValueError):
        return ""


def _read_port():
    """端口跟 serve_config.json 走，缺省 6191（正式端口）。
    8899 只是 11-19 临时改过一次，已回退；这里读配置而不是写死，
    是为了以后改端口只改一处，不至于脚本和服务的端口再次分叉。"""
    try:
        with open(os.path.join(HERE, "serve_config.json"), encoding="utf-8") as fh:
            return int(json.load(fh).get("port", 6191))
    except (OSError, ValueError, TypeError):
        return 6191


TOKEN = _read_token()
PORT = _read_port()
STATE_URL = "http://127.0.0.1:%d/api/state" % PORT + (("?token=" + TOKEN) if TOKEN else "")
KEEP_SECONDS = 24 * 3600
MAX_BYTES = 32 * 1024 * 1024


def _num(v, default=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


DIMS = ("happy", "sad", "angry", "love", "fear", "surprise")


def extract(state):
    e = state.get("e", {}) or {}
    psi = state.get("psi", {}) or {}
    graph = state.get("graph", {}) or {}
    six = {}
    for k in DIMS:
        if k in e:
            six[k] = round(_num(e.get(k)), 4)
    # 2026-12-04 参数合并：原来「想开口的冲动 u」「开口的门槛 θ」两条曲线，现在只留
    # 一条带符号的「表达意愿度」= u − θ。正值=在门槛之上（想开口），负值=还压着
    # （憋着不说），0=恰好到线。两个数仍在 state 里，只是不再当两个独立参数落盘。
    # 顺手删掉「总体情绪强度」——它只是 ‖e‖ 的二次换算，六个维度已经各自在图上。
    u = _num(state.get("urge"))
    theta = _gate_line(state)
    row = {
        "t": int(time.time()),
        "edrive": round(u - theta, 4),
        "r": round(_num(state.get("r_feedback")), 4),
        "edom": round(_num(state.get("e_dom_value")), 4),
        "psiE": round(_num(psi.get("E")), 4),
        "edges": int(_num(graph.get("edges"))),
        "nodes": int(_num(graph.get("nodes"))),
        "suppress": int(_num(state.get("suppress_until"))),
        "streak": int(_num(state.get("streak_count"))),
        # 自主动手的两个参数（2026-11-25）：由插件行为层算出，serve.py 的
        # /api/state 直接带过来。数值单位是 0~1 的强度，不是次数。
        "boredom": round(_num(state.get("boredom")), 4),
        "curiosity": round(_num(state.get("curiosity")), 4),
    }
    if six:
        row["e"] = six
    return row


def _gate_line(state):
    gate = state.get("gate", {}) or {}
    line = _num(gate.get("line"), 0.0)
    if line > 0:
        return line
    eff = _num(state.get("threshold_effective"), 0.0)
    if eff > 0:
        return eff
    return _num((state.get("theta", {}) or {}).get("fire_threshold"), 0.0)


def trim_if_needed():
    try:
        if os.path.getsize(OUT) < MAX_BYTES:
            return
        cutoff = time.time() - KEEP_SECONDS
        kept = []
        with open(OUT, "r", encoding="utf-8") as fh:
            for line in fh:
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if _num(row.get("t")) >= cutoff:
                    kept.append(line)
        tmp = OUT + ".tmp"
        with open(tmp, "w", encoding="utf-8", newline="") as fh:
            fh.writelines(kept)
        os.replace(tmp, OUT)
    except OSError:
        pass


def main():
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    while True:
        try:
            with urllib.request.urlopen(STATE_URL, timeout=5) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
            if payload.get("status") == "ok":
                inner = payload.get("payload", {}) or {}
                state = inner.get("state")
                if isinstance(state, dict) and inner.get("status") == "ok":
                    row = extract(state)
                    with open(OUT, "a", encoding="utf-8", newline="") as fh:
                        fh.write(json.dumps(row, ensure_ascii=False) + "\n")
                    trim_if_needed()
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError, ValueError):
            # 服务重启期间静默等待，不退出
            pass
        time.sleep(1.0)


if __name__ == "__main__":
    main()
