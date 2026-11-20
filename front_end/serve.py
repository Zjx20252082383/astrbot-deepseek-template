# -*- coding: utf-8 -*-
"""小鱼心智控制台的本地后端。

做两件事：
1. 把观测台 HTML 从 http://127.0.0.1:6191/ 提供出去（避免 file:// 打不开 fetch）；
2. 作为 AstrBot 的反向代理：登录拿 dashboard JWT，再把 /api/plug/astrbot_plugin_shihai/{state,cmd}
   转发给真正在跑的心智核。前端只跟本进程说话，数据永远来自同一个 engine 实例。

用法：python serve.py   （然后浏览器打开 http://127.0.0.1:6191/）
"""

from __future__ import annotations

import base64
import json
import mimetypes
import os
import re
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

BASE = Path(__file__).resolve().parent
ROOT = BASE.parent
# AstrBot 运行数据目录：默认取本目录的上一级（front_end 与 data/ 并列时即运行根），
# 若部署位置不同，用环境变量 SHIHAI_DATA_ROOT 指向含 data/ 的目录。
DATA_ROOT = Path(os.environ.get("SHIHAI_DATA_ROOT", str(ROOT)))
HTML_FILE = BASE / "识海心智观测台.html"
CONFIG_FILE = DATA_ROOT / "data" / "cmd_config.json"
LOG_FILE = DATA_ROOT / "data" / "logs" / "astrbot.log"
# 核心每 tick 消费的摄入通道（读取后删除）；短信等外部事件经此写入记忆。
ACTION_LOG_FILE = DATA_ROOT / "data" / "plugin_data" / "shihai" / "action_log.jsonl"
_ingest_lock = threading.Lock()

HOST = "0.0.0.0"
# 正式端口是 6191。8899 只是 11-19 临时改的一次，已回退；
# 端口以 serve_config.json 的 port 为唯一真相源，缺省回到 6191。
PORT = 6191
ASTRBOT = os.environ.get("ASTRBOT_BASE", "http://127.0.0.1:6185")
PLUGIN = "astrbot_plugin_shihai"

# 可选的局域网/令牌配置：存在 serve_config.json 或用环境变量时才放开；
# 直接双击运行仍默认只监听本机、无鉴权。
SERVE_CONFIG = BASE / "serve_config.json"
try:
    if SERVE_CONFIG.exists():
        with open(SERVE_CONFIG, encoding="utf-8") as _fh:
            _cfg_port = json.load(_fh).get("port")
        if _cfg_port:
            PORT = int(_cfg_port)
except Exception:  # noqa: BLE001 - 配置坏了就按缺省端口跑
    pass


def _load_serve_config() -> dict:
    try:
        with open(SERVE_CONFIG, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:  # noqa: BLE001
        return {}


_scfg = _load_serve_config()
HOST = os.environ.get("SHIHAI_HOST", str(_scfg.get("host", "127.0.0.1")))
ACCESS_TOKEN = os.environ.get("SHIHAI_TOKEN", str(_scfg.get("token", "")))
# 主人的归属标签：图谱里 sender 存的是角色名（owner / bot / 空），不是 QQ 号。
# 前端拿这个值判断"这条是不是鑫鑫的"，用于区分着色。
OWNER_SENDER = os.environ.get("SHIHAI_OWNER_LABEL", str(_scfg.get("owner_label", "owner"))).strip()

_LOG_RE = re.compile(r"^\[(?P<ts>[^\]]+)\]\s+\[(?P<src>[^\]]+)\]\s+\[(?P<lvl>[A-Z]+)\]\s+\[(?P<loc>[^\]]+)\]:\s*(?P<msg>.*)$")
_LEVEL_CN = {"INFO": "INFO", "WARN": "WARNING", "WARNING": "WARNING", "ERROR": "ERROR",
             "DEBUG": "DEBUG", "CRIT": "ERROR", "CRITICAL": "ERROR"}


def _append_action_log(text: str, now: float | None = None) -> None:
    """把一条外部事件按核心摄入格式追加到 action_log.jsonl（每行一个 JSON）。"""
    text = (text or "").strip()
    if not text:
        return
    entry = {"text": text, "ts": float(now or time.time())}
    with _ingest_lock:
        ACTION_LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
        with open(ACTION_LOG_FILE, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")


# ---------- 短信非 LLM 规则过滤（写 action_log 之前拦截，无外部依赖） ----------
FILTER_STATS_FILE = BASE / "sms_filter_stats.json"
_URL_RE = re.compile(r"https?://[^\s]+|www\.[^\s]+", re.IGNORECASE)
_DEFAULT_VERIFY_KW = ["验证码", "校验码", "动态码", "安全码", "验证代码", "短信码", "口令", "取件码"]
_DEFAULT_MARKETING_KW = ["退订", "回T", "回TD", "回N", "回t", "拒收", "免打扰", "拒绝接收"]


class SmsFilter:
    """纯规则、无 LLM、无外部依赖的短信前置过滤。线程安全，计数持久化。"""

    def __init__(self, cfg: dict):
        self.cfg = cfg or {}
        self.lock = threading.Lock()
        vcfg = self.cfg.get("verification", {})
        lo = max(1, int(vcfg.get("min_digits", 4)))
        hi = max(lo, int(vcfg.get("max_digits", 8)))
        self._digit_re = re.compile(r"(?<!\d)\d{" + str(lo) + r"," + str(hi) + r"}(?!\d)")
        self._hits: dict[str, list[float]] = {}
        self.stats = self._load_stats()

    def enabled(self) -> bool:
        return bool(self.cfg.get("enabled", True))

    def _load_stats(self) -> dict:
        base = {"total": 0, "passed": 0, "dropped": 0, "truncated": 0,
                "by_reason": {}, "recent_blocked": []}
        try:
            if FILTER_STATS_FILE.exists():
                with open(FILTER_STATS_FILE, "r", encoding="utf-8") as fh:
                    saved = json.load(fh)
                for k in base:
                    if k in saved:
                        base[k] = saved[k]
        except Exception:  # noqa: BLE001
            pass
        return base

    def _save_stats(self) -> None:
        try:
            with open(FILTER_STATS_FILE, "w", encoding="utf-8") as fh:
                json.dump(self.stats, fh, ensure_ascii=False, indent=2)
        except Exception:  # noqa: BLE001
            pass

    def _drop(self, reason: str, sender: str, content: str) -> tuple:
        self.stats["dropped"] += 1
        self.stats["by_reason"][reason] = self.stats["by_reason"].get(reason, 0) + 1
        self.stats["recent_blocked"].append({
            "ts": int(time.time()), "sender": sender, "reason": reason,
            "content": (content or "")[:80]})
        self.stats["recent_blocked"] = self.stats["recent_blocked"][-20:]
        self._save_stats()
        return False, reason, content

    def snapshot(self) -> dict:
        with self.lock:
            return json.loads(json.dumps(self.stats, ensure_ascii=False))

    def check(self, sender: str, content: str) -> tuple:
        """返回 (是否放行, 原因, 可能截断后的正文)。调用方已确认 enabled。"""
        now = time.time()
        with self.lock:
            sender = (sender or "").strip()
            text = (content or "").strip()
            self.stats["total"] += 1

            cap = int(self.cfg.get("max_length", 200) or 0)
            if cap and len(text) > cap:
                text = text[:cap]
                self.stats["truncated"] += 1

            block = [str(x).strip() for x in self.cfg.get("sender_blocklist", [])]
            if sender and sender in block:
                return self._drop("blocklist", sender, content)

            allow = [str(x).strip() for x in self.cfg.get("sender_allowlist", [])]
            if allow and sender not in allow:
                return self._drop("not_allowlisted", sender, content)

            rl = self.cfg.get("rate_limit", {})
            if rl.get("enabled", True):
                limit = int(rl.get("per_minute", 5))
                arr = [t for t in self._hits.get(sender, []) if now - t < 60]
                if len(arr) >= limit:
                    self._hits[sender] = arr
                    return self._drop("rate_limited", sender, content)
                arr.append(now)
                self._hits[sender] = arr

            v = self.cfg.get("verification", {})
            if v.get("enabled", True):
                kws = v.get("keywords", _DEFAULT_VERIFY_KW)
                if any(k in content for k in kws) and self._digit_re.search(content):
                    return self._drop("verification", sender, content)

            mk = self.cfg.get("marketing", {})
            if mk.get("enabled", True):
                kws = mk.get("keywords", _DEFAULT_MARKETING_KW)
                prefixes = [str(x).strip() for x in mk.get("sender_prefixes", [])]
                if any(k in content for k in kws) or \
                        (sender and any(sender.startswith(p) for p in prefixes)):
                    return self._drop("marketing", sender, content)

            pl = self.cfg.get("pure_link", {})
            if pl.get("enabled", True) and not _URL_RE.sub("", content).strip():
                return self._drop("pure_link", sender, content)

            self.stats["passed"] += 1
            self._save_stats()
            return True, "ok", text


SMS_FILTER = SmsFilter(_scfg.get("sms_filter", {}))


def _read_tail(path: Path, limit: int = 400) -> list[str]:
    """按字节倒着读，避免把 19MB 的全量日志读进内存。"""
    if not path.exists():
        return []
    with open(path, "rb") as fh:
        fh.seek(0, os.SEEK_END)
        size = fh.tell()
        block = min(size, 512 * 1024)
        fh.seek(size - block)
        raw = fh.read().decode("utf-8", "replace")
    return raw.splitlines()[-limit:]


_WORD_MAP = (("dafeiyu_core", "shihai_core"), ("dafeiyu", "shihai"), ("小鱼", "数字生命体"), ("小助手", "数字生命体"))


def _sanitize(text):
    """日志常带插件内部旧模块名，展示前统一改写。"""
    if not text:
        return text
    for a, b in _WORD_MAP:
        text = text.replace(a, b)
    return text


def _log_rows(limit: int = 120):
    rows = []
    for line in _read_tail(LOG_FILE, limit * 2):
        line = line.rstrip()
        if not line:
            continue
        m = _LOG_RE.match(line)
        if m:
            rows.append({
                "ts": m.group("ts")[11:19] if len(m.group("ts")) > 11 else m.group("ts"),
                "level": _LEVEL_CN.get(m.group("lvl").upper(), m.group("lvl").upper()),
                "src": m.group("loc"),
                "text": _sanitize(m.group("msg").strip()),
            })
        elif rows:
            rows[-1]["text"] += " " + line.strip()
    for r in rows:
        r["text"] = _sanitize(r["text"])
    return rows[-limit:]


def _port_open(host: str, port: int, timeout: float = 0.6) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _established_to(port: int) -> int:
    """数一下有多少条已建立的连接到该端口：反向 ws 里就是 QQ 侧真的连上来了。"""
    try:
        import psutil  # 可选依赖
    except Exception:  # noqa: BLE001
        return -1
    n = 0
    for conn in psutil.net_connections(kind="inet"):
        if conn.status != "ESTABLISHED":
            continue
        try:
            if conn.laddr and conn.laddr.port == port:
                n += 1
        except Exception:  # noqa: BLE001
            continue
    return n


def _platform_ports():
    ports = []
    try:
        with open(CONFIG_FILE, "r", encoding="utf-8-sig") as fh:
            cfg = json.load(fh)
        for item in cfg.get("platform") or []:
            p = item.get("ws_reverse_port") or item.get("port")
            if p:
                ports.append(int(p))
    except Exception:  # noqa: BLE001
        pass
    return ports or [6199]


def _link_state():
    astrbot_up = False
    try:
        req = urllib.request.Request(ASTRBOT + "/api/stat/start-time")
        with urllib.request.urlopen(req, timeout=3) as resp:
            astrbot_up = resp.status == 200
    except Exception:  # noqa: BLE001
        astrbot_up = _port_open("127.0.0.1", int(ASTRBOT.rsplit(":", 1)[-1]))
    ports = _platform_ports()
    qq = False
    detail = []
    for p in ports:
        est = _established_to(p)
        if est > 0:
            qq = True
        detail.append({"port": p, "established": est, "listening": _port_open("127.0.0.1", p)})
    return {"astrbot": astrbot_up, "qq": qq, "platforms": detail, "at": int(time.time())}


_lock = threading.Lock()
_token = {"value": "", "at": 0.0}


def _dashboard_auth() -> tuple[str, str]:
    with open(CONFIG_FILE, "r", encoding="utf-8-sig") as fh:
        cfg = json.load(fh)
    dash = cfg.get("dashboard") or {}
    return str(dash.get("username", "astrbot")), str(dash.get("password", ""))


def _http_json(method: str, url: str, body=None, token: str = "", timeout=8):
    data = None
    headers = {"Accept": "application/json"}
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json; charset=utf-8"
    if token:
        headers["Authorization"] = "Bearer " + token
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.status, json.loads(resp.read().decode("utf-8-sig"))


def ensure_token(force: bool = False) -> str:
    with _lock:
        if not force and _token["value"] and time.time() - _token["at"] < 1800:
            return _token["value"]
        user, pwd = _dashboard_auth()
        status, payload = _http_json(
            "POST", ASTRBOT + "/api/auth/login", {"username": user, "password": pwd})
        if payload.get("status") != "ok":
            raise RuntimeError("dashboard 登录失败")
        _token["value"] = payload["data"]["token"]
        _token["at"] = time.time()
        return _token["value"]


def call_plugin(method: str, tail: str, body=None, plugin: str | None = None):
    """tail = 'state' | 'action' | ...；plugin 默认走老前缀，新能力传 PLUGIN_WEB。

    401 时刷新 token 重试一次。
    """
    plug = plugin or PLUGIN
    url = f"{ASTRBOT}/api/plug/{plug}/{tail}"
    for attempt in (0, 1):
        token = ensure_token(force=attempt == 1)
        try:
            return _http_json(method, url, body, token)
        except urllib.error.HTTPError as e:
            if e.code == 401 and attempt == 0:
                continue
            raw = e.read().decode("utf-8", "replace")[:400]
            raise RuntimeError(f"HTTP {e.code}: {raw}")
    raise RuntimeError("鉴权失败")


# ==================== 手机聊天：人格 / 记忆 / 模型 ====================
# 插件的 Web API 前缀是目录名本身；旧的 PLUGIN 常量留给观测台不动。
PLUGIN_WEB = "astrbot_plugin_shihai_behavior"
CHAT_FILE = BASE / "chat_history.json"
CHAT_LOCK = threading.Lock()
CHAT_MAX = 24                     # 每次带给模型的最近条数
COVER_BASE = os.environ.get("AI_COVER_BASE", "http://127.0.0.1:18888").rstrip("/")
COVER_MODEL = os.environ.get("AI_COVER_MODEL", "大肥鱼")
PLUGIN_CONFIG = DATA_ROOT / "data" / "config" / "astrbot_plugin_shihai_behavior_config.json"
GRAPH_FILE = DATA_ROOT / "data" / "plugin_data" / "shihai" / "shihai_graph.json"

# QQ 侧对话真正注入的记忆是 memory_v2（事实 + 事件摘要），不是 shihai_graph。
# 老图谱只服务情绪/冲动等行为决策，不参与回答文本；手机端要"记得跟 QQ 一样"，
# 就必须读同一份 memory_v2，读老图谱只会答得似是而非。
MEM_V2_DIR = DATA_ROOT / "data" / "plugin_data" / "astrbot_plugin_qq_toolbox" / "memory_v2"
MEM_FACT = MEM_V2_DIR / "fact.json"
MEM_EVENT = MEM_V2_DIR / "event_snapshot.json"
# memory/add 要按主人号记名。号不写死：环境变量 SHIHAI_OWNER_QID 优先，
# 其次 serve_config.json 的 owner_qid（该文件已在 .gitignore 内，只存本机）。
OWNER_QID = os.environ.get("SHIHAI_OWNER_QID") or str(_scfg.get("owner_qid", ""))
MEM_CACHE: dict[str, tuple[float, list]] = {}

# 人格提示词不写进仓库：真实文本放 front_end/persona.local.txt（已 gitignore）
# 或环境变量 SHIHAI_PERSONA；都没有时用中性模板。
def _load_persona() -> str:
    env = (os.environ.get("SHIHAI_PERSONA") or "").strip()
    if env:
        return env
    p = BASE / "persona.local.txt"
    try:
        if p.exists():
            text = p.read_text(encoding="utf-8").strip()
            if text:
                return text
    except Exception:
        pass
    return ("你是一个陪伴型对话助手，说话自然口语化。发言要短：一次只说一两句，"
            "不写小作文、不罗列；一条消息里不要换行，长内容拆成几条短消息分别发。"
            "这是手机上的私聊，不用加 @，也不用点名。")


PERSONA_BASE = _load_persona()

_EMO_CN = {"happy": "开心", "sad": "难过", "angry": "有点气",
           "fear": "发怵", "love": "黏人", "surprise": "好奇"}
# 「底色偏X」要的是形容底色，不是形容她此刻在黏人：「底色偏黏人」读着别扭，
# 用这一套中性色调词。只在情绪值低于 _MOOD_MIN 时用。
_EMO_TONE = {"happy": "明快", "sad": "低落", "angry": "憋着气",
             "fear": "有点怯", "love": "亲近", "surprise": "好奇"}
_GOAL_CN = {"g_relation": "跟鑫鑫亲近", "g_memory": "记点东西",
            "g_self": "顾自己", "g_avoid": "躲开烦的"}


def _today() -> str:
    return time.strftime("%Y-%m-%d")


def _chat_load() -> dict:
    try:
        with open(CHAT_FILE, "r", encoding="utf-8-sig") as fh:
            data = json.load(fh)
        if isinstance(data, dict) and isinstance(data.get("items"), list):
            return data
    except Exception:  # noqa: BLE001
        pass
    return {"date": _today(), "items": []}


def _chat_save(data: dict) -> None:
    tmp = CHAT_FILE.with_name(CHAT_FILE.name + ".tmp")
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False)
        os.replace(tmp, CHAT_FILE)
    except Exception:  # noqa: BLE001
        pass


def _persona_hint() -> str:
    try:
        with open(PLUGIN_CONFIG, "r", encoding="utf-8-sig") as fh:
            cfg = json.load(fh)
        return str((cfg.get("persona") or {}).get("persona_hint") or "").strip()
    except Exception:  # noqa: BLE001
        return ""


def _mem_load(path, key: str) -> list:
    """按 mtime 缓存的 JSON 读取：整份 fact/event 有 700KB 上下，每轮都解析太浪费。"""
    try:
        mt = path.stat().st_mtime
    except Exception:  # noqa: BLE001
        return []
    cached = MEM_CACHE.get(key)
    if cached and cached[0] == mt:
        return cached[1]
    try:
        with open(path, "r", encoding="utf-8-sig") as fh:
            data = json.load(fh)
    except Exception:  # noqa: BLE001
        return cached[1] if cached else []
    if isinstance(data, dict):
        data = list((data.get("items") or data.get("facts") or {}).values()) \
            if not isinstance(data.get("items"), list) else data["items"]
    if not isinstance(data, list):
        data = []
    MEM_CACHE[key] = (mt, data)
    return data


def _mem_text(row: dict) -> str:
    """把三元组拼回一句人话，和 /记忆 指令的输出格式保持一致。"""
    subj = str(row.get("subject") or "").strip()
    pred = str(row.get("predicate") or "").strip()
    obj = str(row.get("obj") or "").strip()
    if not obj:
        return ""
    return f"{subj}{pred}：{obj}" if pred else f"{subj}：{obj}"


def _recall_memory(query: str, top: int = 6, skip: list[str] | None = None) -> list[str]:
    """在 QQ 侧真正用的那份事实库里找相关记忆。

    这里不走语义向量：memory_v2 的 fact 是结构化短句，用 2-gram 命中 +
    权重排序，命中的必然是这句话里真出现过的词，比向量扩散更不容易跑偏。
    """
    q = str(query or "").strip()
    if not q:
        return []
    rows = _mem_load(MEM_FACT, "fact")
    if not rows:
        return []
    grams = {q[i:i + 2] for i in range(max(1, len(q) - 1))}
    grams = {g for g in grams if len(g) == 2}
    if not grams:
        grams = {q}
    skip_set = {s.strip() for s in (skip or []) if s and s.strip()}
    scored = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        if row.get("invalidated"):
            continue
        text = _mem_text(row)
        if not text:
            continue
        hit = sum(1 for g in grams if g in text)
        if not hit:
            continue
        try:
            w = float(row.get("weight") or 0)
        except Exception:  # noqa: BLE001
            w = 0.0
        scored.append((hit * 1.0 + w, text))
    scored.sort(key=lambda x: -x[0])
    out = []
    for _, text in scored:
        bare = text.split("：", 1)[-1].strip()
        if bare in skip_set:
            continue
        if text in out:
            continue
        out.append(text)
        if len(out) >= top:
            break
    return out


def _recent_events(limit: int = 12, skip: list[str] | None = None) -> list[str]:
    """取 QQ 侧最近冻结下来的对话摘要。

    memory_v2 的 event content 已经是"这一小段聊了什么"的完整摘要
    （「认识第20天，鑫鑫说要告别：…账上还有220元…」），比老图谱那句
    生切下来的「聊到：xxx」信息量大得多，直接拿来当"最近聊过"最省事。
    """
    rows = _mem_load(MEM_EVENT, "event")
    if not rows:
        return []
    evs = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        if str(row.get("status") or "committed") != "committed":
            continue
        c = str(row.get("content") or "").strip()
        if not c:
            continue
        try:
            ts = float(row.get("ts") or row.get("frozen_at") or 0)
        except Exception:  # noqa: BLE001
            ts = 0.0
        evs.append((ts, c))
    evs.sort(key=lambda x: x[0])
    skip_set = {s.strip() for s in (skip or []) if s and s.strip()}
    out = []
    for _, c in reversed(evs):
        if c.strip() in skip_set:
            continue
        out.append(c)
        if len(out) >= limit:
            break
    return out


def _remember_memory(text: str, sender: str = "owner") -> None:
    """把手机端说的话写进 QQ 那份事实库，两边从此共用同一套记忆。

    走插件自己的 /memory/add（内部是 add_fact + 落盘），所以 QQ 侧下一次
    recall 立刻就能捞到；不直改 fact.json —— 那份文件是内存状态的落盘快照，
    直接写会被插件下一次保存覆盖回去。

    这个接口没有 weight 参数，写进去一律是 is_core（0.85、不衰减），
    所以门槛要自己守住：问句、太短、太杂的都不写，
    否则聊上几百轮会把 537 条正经事实淹成一堆"我刚刚说啥来着"。
    """
    clean = str(text or "").strip()
    if len(clean) < 6 or len(clean) > 60:      # 太短没价值，太长是复述不是事实
        return
    if clean.endswith(("?", "？", "吗", "呢", "么")):   # 问句不是"关于他的事"
        return
    if any(k in clean for k in ("怎么样", "是什么", "为什么", "多少", "记不记得", "还记")):
        return
    try:
        call_plugin("POST", "memory/add",
                    {"sender": OWNER_QID, "text": clean},
                    plugin=PLUGIN_WEB)
    except Exception:  # noqa: BLE001
        pass


# 主导情绪低于这个值就不报具体情绪。六维都落在 0.02 上下时 max() 只是「相对最大」，
# 把 love=0.015 说成「黏人」，鑫鑫会以为她当真黏着，实际是平静——11-20 已被问到过。
_MOOD_MIN = 0.05


def _dom_mood(e) -> tuple[str, str, float]:
    """取主导情绪：(维度, 中文词, 数值)。低于 _MOOD_MIN 时中文词返回空串。"""
    if not isinstance(e, dict) or not e:
        return "", "", 0.0
    try:
        dom = max(e, key=lambda k: float(e.get(k) or 0))
        val = float(e.get(dom) or 0)
    except Exception:  # noqa: BLE001
        return "", "", 0.0
    if val < _MOOD_MIN:
        return dom, "", val
    return dom, _EMO_CN.get(dom, dom), val


def _mood_brief() -> tuple[str, str]:
    """从插件实时状态里取一句情绪 + 最想要的，给模型当现状。取不到就留空。"""
    try:
        _, payload = call_plugin("GET", "state")
        state = (payload or {}).get("state") or {}
    except Exception:  # noqa: BLE001
        return "", ""
    e = state.get("e") or {}
    dom, moods, val = _dom_mood(e)
    if not e:
        return "", ""
    goals = state.get("goals") or {}
    want = ""
    if isinstance(goals, dict) and goals:
        try:
            g = max(goals, key=lambda k: float(goals.get(k) or 0))
            want = _GOAL_CN.get(g, "")
        except Exception:  # noqa: BLE001
            want = ""
    if not moods:
        # 低值：只给方向、报「平静」，不把 0.015 说成具体情绪，也不报百分比
        talk = f"心情很平静，底色偏{_EMO_TONE.get(dom, dom)}" if dom else "心情很平静"
        line = talk + (f"，这会儿最想{want}" if want else "")
        return "", line
    line = f"心情偏{moods}（{val:.2f}）"
    if want:
        line += f"，这会儿最想{want}"
    return moods, line


def _llm_config() -> tuple[str, str, str]:
    with open(CONFIG_FILE, "r", encoding="utf-8-sig") as fh:
        cfg = json.load(fh)
    base = key = ""
    for src in (cfg.get("provider_sources") or []):
        if not isinstance(src, dict) or src.get("id") != "aliyun_bailian_source":
            continue
        base = str(src.get("api_base") or "").rstrip("/")
        ks = src.get("key")
        if isinstance(ks, list):
            key = str(ks[0]) if ks else ""
        else:
            key = str(ks or "")
        break
    model = "deepseek-v4.1-flash-1017"
    pid = str((cfg.get("provider_settings") or {}).get("default_provider_id") or "")
    if "/" in pid:
        model = pid.split("/", 1)[1]
    return base, key, model


def _llm_chat(messages: list, timeout: int = 60) -> str:
    base, key, model = _llm_config()
    if not base or not key:
        raise RuntimeError("没找到可用的模型配置")
    body = {"model": model, "messages": messages,
            "temperature": 0.85, "max_tokens": 700}
    req = urllib.request.Request(
        base + "/chat/completions",
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": "Bearer " + key},
        method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", "replace")
    payload = json.loads(raw)
    choices = payload.get("choices") or []
    if not choices:
        raise RuntimeError("模型没返回内容")
    msg = (choices[0] or {}).get("message") or {}
    return str(msg.get("content") or "").strip()


def _speak_b64(text: str) -> str | None:
    """让插件把这句话合成语音，返回 data URI；失败就返回 None（文字照样能用）。"""
    if not text:
        return None
    try:
        _, payload = call_plugin("POST", "action", {
            "module": "voice", "action": "speak",
            "params": {"text": text[:300]}}, plugin=PLUGIN_WEB)
        data = payload.get("data") if isinstance(payload.get("data"), dict) else payload
        return (data or {}).get("audio") or None
    except Exception:  # noqa: BLE001
        return None



def call_dashboard(method: str, path: str, body=None, query: str = ""):
    """转发到 dashboard 原生 /api 路径（cron/persona），401 自动重登一次。"""
    url = ASTRBOT + path + (("?" + query) if query else "")
    for attempt in (0, 1):
        token = ensure_token(force=attempt == 1)
        try:
            return _http_json(method, url, body, token)
        except urllib.error.HTTPError as e:
            if e.code == 401 and attempt == 0:
                continue
            raw = e.read().decode("utf-8", "replace")[:500]
            try:
                return e.code, json.loads(raw)
            except ValueError:
                return e.code, {"status": "error", "message": raw}
    raise RuntimeError("鉴权失败")


def _default_session() -> str:
    """根据当前平台 id 与用户 QQ 拼出 cron 目标会话。"""
    platform_id = "qq"
    try:
        with open(CONFIG_FILE, "r", encoding="utf-8-sig") as fh:
            cfg = json.load(fh)
        plats = cfg.get("platform") or []
        if plats:
            platform_id = str(plats[0].get("id") or platform_id)
    except Exception:  # noqa: BLE001
        pass
    return f"{platform_id}:FriendMessage:1000000001"


GRAPH_FILE = ROOT / "data" / "plugin_data" / "shihai" / "shihai_graph.json"
TASKS_FILE = ROOT / "data" / "plugin_data" / "shihai" / "tasks.json"
TASK_CONTEXT_FILE = ROOT / "data" / "plugin_data" / "shihai" / "task_context.json"


def _read_json_file(path: Path):
    with open(path, "r", encoding="utf-8-sig") as fh:
        return json.load(fh)


DEFAULT_TASK_CONTEXT = {
    "timezone": "Asia/Shanghai",
    "class_end": "16:00",
    "station_close": "18:00",
    "walk_minutes": 8,
    "pickup_location": "菜鸟驿站",
    "quiet_hours": [23, 7],
    "remind_before_close_minutes": 90,
}
_HHMM_RX = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")


def _write_json_atomic(path: Path, data) -> None:
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def _as_hhmm(value: str) -> str:
    m = _HHMM_RX.match(str(value).strip())
    if not m:
        return ""
    return "%02d:%s" % (int(m.group(1)), m.group(2))


def _update_task_context(patch: dict):
    """校验并合并写回 task_context.json，返回 (ok, message, merged)。"""
    current = {}
    try:
        current = _read_json_file(TASK_CONTEXT_FILE)
    except (OSError, ValueError):
        current = {}
    merged = dict(DEFAULT_TASK_CONTEXT)
    merged.update({k: v for k, v in current.items() if k in DEFAULT_TASK_CONTEXT})
    errors = []

    if "class_end" in patch:
        v = _as_hhmm(patch["class_end"])
        if v:
            merged["class_end"] = v
        else:
            errors.append("下课时间需为 HH:MM")
    if "station_close" in patch:
        v = _as_hhmm(patch["station_close"])
        if v:
            merged["station_close"] = v
        else:
            errors.append("驿站关门时间需为 HH:MM")
    if "walk_minutes" in patch:
        try:
            iv = int(str(patch["walk_minutes"]).strip())
            if iv >= 1:
                merged["walk_minutes"] = iv
            else:
                errors.append("步行分钟需为正整数")
        except ValueError:
            errors.append("步行分钟需为整数")
    if "pickup_location" in patch:
        v = str(patch["pickup_location"]).strip()
        if v:
            merged["pickup_location"] = v
        else:
            errors.append("取件地点不能为空")
    if "remind_before_close_minutes" in patch:
        try:
            iv = int(str(patch["remind_before_close_minutes"]).strip())
            if iv >= 1:
                merged["remind_before_close_minutes"] = iv
            else:
                errors.append("提前提醒分钟需为正整数")
        except ValueError:
            errors.append("提前提醒分钟需为整数")
    if "quiet_hours" in patch:
        try:
            qh = patch["quiet_hours"]
            if isinstance(qh, list) and len(qh) == 2:
                a, b = int(qh[0]), int(qh[1])
                if 0 <= a <= 23 and 0 <= b <= 23:
                    merged["quiet_hours"] = [a, b]
                else:
                    errors.append("静默时段小时需在 0-23")
            else:
                errors.append("静默时段需为两个小时值")
        except (ValueError, TypeError):
            errors.append("静默时段格式有误")

    if errors:
        return False, "；".join(errors), merged
    merged["source"] = "user_configured"
    _write_json_atomic(TASK_CONTEXT_FILE, merged)
    return True, "ok", merged


def _memory_items(q: str = "", limit: int = 30, offset: int = 0, sort: str = "created"):
    """直接读图谱文件，返回记忆节点（只读，不经过会自行覆写的 engine）。"""
    with open(GRAPH_FILE, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    nodes = data.get("nodes", {})
    q = (q or "").strip().lower()
    items = []
    for nid, nd in nodes.items():
        content = str(nd.get("content", ""))
        if q and q not in content.lower():
            continue
        items.append({
            "id": nid,
            "type": str(nd.get("type", "") or ""),
            "sender": str(nd.get("sender", "") or ""),
            "content": content,
            "created": int(nd.get("created", 0) or 0),
            "a": round(float(nd.get("a", 0) or 0), 3),
        })
    if sort == "active":
        items.sort(key=lambda x: x["a"], reverse=True)
    else:
        items.sort(key=lambda x: x["created"], reverse=True)
    total = len(items)
    return total, items[offset:offset + limit]


def _graph_payload(max_nodes: int = 2500, max_edges: int = 5000) -> dict:
    """记忆星云数据：只读图谱文件，返回裁剪后的节点与边。

    裁剪口径（为什么不是全量）：
      · 节点按 激活度 a / 连边数 / 最近活跃 的合成分降序取前 N；
      · 边只保留两端都在保留集里的，按权重降序取前 M；
      · 边用节点索引 [ui, vi, w] 压缩，比 [id, id, w] 省一半体积。
    全量推给浏览器会让首帧卡住，而权重极低的边在视觉上本来就是噪声。
    """
    with open(GRAPH_FILE, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    raw_nodes = data.get("nodes", {}) or {}
    raw_edges = data.get("edges", []) or []

    deg = {}
    parsed_edges = []
    for row in raw_edges:
        try:
            u, v, w = str(row[0]), str(row[1]), float(row[2])
        except (TypeError, ValueError, IndexError):
            continue
        if u not in raw_nodes or v not in raw_nodes:
            continue
        parsed_edges.append((u, v, w))
        deg[u] = deg.get(u, 0) + 1
        deg[v] = deg.get(v, 0) + 1

    max_deg = max(deg.values()) if deg else 1
    scored = []
    for nid, nd in raw_nodes.items():
        try:
            a = float(nd.get("a", 0) or 0)
            la = float(nd.get("last_active", 0) or 0)
        except (TypeError, ValueError):
            a, la = 0.0, 0.0
        d = deg.get(str(nid), 0) / max_deg
        score = a * 0.55 + d * 0.35 + (min(1.0, max(0.0, la / 1.7e9)) * 0.10)
        scored.append((score, str(nid)))
    scored.sort(reverse=True)
    keep = [nid for _s, nid in scored[:max_nodes]]
    keep_set = set(keep)
    idx = {nid: i for i, nid in enumerate(keep)}

    nodes = []
    for nid in keep:
        nd = raw_nodes.get(nid, {}) or {}
        try:
            a = round(min(1.0, max(0.0, float(nd.get("a", 0) or 0))), 3)
        except (TypeError, ValueError):
            a = 0.0
        nodes.append({
            "id": nid,
            "c": str(nd.get("content", ""))[:120],
            "t": str(nd.get("type", "") or ""),
            "s": str(nd.get("sender", "") or ""),
            "a": a,
            "d": deg.get(nid, 0),
            "ts": int(float(nd.get("created", 0) or 0)),
        })

    edges = []
    for u, v, w in parsed_edges:
        if u in keep_set and v in keep_set:
            edges.append((idx[u], idx[v], round(float(w), 3)))
    edges.sort(key=lambda e: e[2], reverse=True)
    edges = edges[:max_edges]

    return {
        "nodes": nodes,
        "edges": edges,
        "owner": OWNER_SENDER,
        "stats": {
            "total_nodes": len(raw_nodes),
            "total_edges": len(parsed_edges),
            "shown_nodes": len(nodes),
            "shown_edges": len(edges),
        },
    }


class Handler(BaseHTTPRequestHandler):
    server_version = "ShihaiConsole/1.0"

    def log_message(self, fmt, *args):  # 安静一点
        pass

    def _is_private_client(self) -> bool:
        """内网设备免 token：服务绑 0.0.0.0 但没有公网映射，
        内网互访（手机、同网段设备）不该被鉴权挡在 401 页。"""
        ip = str(self.client_address[0] if self.client_address else "")
        if ip in ("127.0.0.1", "::1"):
            return True
        if ip.startswith("10.") or ip.startswith("192.168."):
            return True
        if ip.startswith("172."):
            try:
                return 16 <= int(ip.split(".")[1]) <= 31
            except (IndexError, ValueError):
                return False
        return False

    def _check_access(self) -> bool:
        if not ACCESS_TOKEN:
            return True
        if self._is_private_client():
            return True
        if self.headers.get("X-Token") == ACCESS_TOKEN:
            return True
        parsed = urllib.parse.urlparse(self.path)
        query = urllib.parse.parse_qs(parsed.query)
        if query.get("token", [""])[0] == ACCESS_TOKEN:
            return True
        for part in self.headers.get("Cookie", "").split(";"):
            if part.strip() == "shihai_token=" + ACCESS_TOKEN:
                return True
        return False

    def _send(self, code: int, payload, ctype="application/json; charset=utf-8"):
        raw = payload if isinstance(payload, bytes) else json.dumps(
            payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        if ACCESS_TOKEN:
            self.send_header("Set-Cookie",
                             f"shihai_token={ACCESS_TOKEN}; Path=/; Max-Age=31536000")
        self.end_headers()
        try:
            self.wfile.write(raw)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _read_body(self):
        try:
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length).decode("utf-8") if length else ""
            return json.loads(raw or "{}")
        except Exception:  # noqa: BLE001
            return {}

    # ==================== 手机聊天：动作入口 ====================
    def _chat_api(self):
        """POST /api/chat —— 拼人格 + 状态，调模型，必要时顺手合成语音。"""
        body = self._read_body() or {}
        text = str(body.get("text") or "").strip()[:2000]
        if not text:
            self._send(400, {"status": "error", "message": "说点什么吧"})
            return
        want_voice = bool(body.get("voice"))
        with CHAT_LOCK:
            hist = _chat_load()
            # 跨天不再清空，只把 date 推到今天；历史条目继续接着往下排。
            hist["date"] = _today()
            items = list(hist.get("items") or [])
            mood, mood_line = _mood_brief()
            parts = [PERSONA_BASE]
            hint = _persona_hint()
            if hint:
                parts.append(hint)
            if mood_line:
                parts.append("你眼下的状态：" + mood_line)
            # 同一份记忆：QQ 私聊、刷抖音、手机这边说的都在 memory_v2 里。
            # 分两路取：最近聊的按时间拿摘要，沾边的事实按关键词拿。
            skip = [str(m.get("text") or "") for m in items[-CHAT_MAX:]]
            recent = _recent_events(12, skip=skip)
            if recent:
                parts.append(
                    "你们最近真的聊过这些（是已经发生的事实，不是猜测；"
                    "问到相关的事就照这个答，别再问一遍）：\n"
                    + "\n".join("- " + r for r in recent)
                )
            mem = _recall_memory(text, top=8, skip=skip)
            if mem and recent:          # 去重：同一件事别在「最近」和「记得」里各出现一次
                tail = {r.split("：", 1)[-1].strip() for r in recent}
                mem = [m for m in mem if m.split("：", 1)[-1].strip() not in tail]
            if mem:
                parts.append(
                    "你还记得这些（都是你们之间真发生过的事，提起来就自然接着用）：\n"
                    + "\n".join("- " + m for m in mem)
                )
            parts.append("现在是 " + time.strftime("%H:%M") + "，你在手机上跟鑫鑫私聊。")
            msgs = [{"role": "system", "content": "\n".join(parts)}]
            for m in items[-CHAT_MAX:]:
                role = m.get("role")
                if role in ("user", "assistant"):
                    msgs.append({"role": role, "content": str(m.get("text") or "")})
            msgs.append({"role": "user", "content": text})
            try:
                reply = _llm_chat(msgs)
            except Exception as exc:  # noqa: BLE001
                items.append({"role": "user", "text": text, "ts": time.time()})
                hist["items"] = items[-400:]
                _chat_save(hist)
                self._send(200, {"status": "error", "message": str(exc)})
                return
            reply = (reply or "……嗯。").strip()
            items.append({"role": "user", "text": text, "ts": time.time()})
            items.append({"role": "assistant", "text": reply, "ts": time.time()})
            hist["items"] = items[-400:]
            _chat_save(hist)
        # 写回 memory_v2 放在锁外：add_fact 要落整份 fact.json，别占着聊天锁。
        # 只记他说的话不记自己的回复，跟 QQ 侧一致（那边冻的 event 也是以 owner 为主）。
        _remember_memory(text)
        audio = None
        if want_voice:
            audio = _speak_b64(reply)
        self._send(200, {"status": "ok", "reply": reply, "audio": audio, "mood": mood})

    def _voice_api(self, action: str):
        """POST /api/voice/{speak,sing} —— 文本进，base64 wav 出。"""
        body = self._read_body() or {}
        text = str(body.get("text") or "").strip()
        if not text:
            self._send(400, {"status": "error", "message": "要合成什么？"})
            return
        try:
            _, payload = call_plugin("POST", "action", {
                "module": "voice", "action": action,
                "params": {"text": text, "emotion": "" if action != "sing" else "sing"},
            }, plugin=PLUGIN_WEB)
            data = payload.get("data") if isinstance(payload.get("data"), dict) else payload
            audio = (data or {}).get("audio")
            if not audio:
                raise RuntimeError(str(payload)[:160])
            self._send(200, {"status": "ok", "audio": audio,
                             "mime": (data or {}).get("mime"),
                             "chars": (data or {}).get("chars")})
        except Exception as exc:  # noqa: BLE001
            self._send(200, {"status": "error", "message": str(exc)})

    def _stt_api(self):
        """POST /api/voice/stt —— 把 multipart 原样转给插件的 voice/stt。"""
        try:
            n = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(n) if n else b""
            if not raw:
                self._send(400, {"status": "error", "message": "没收到音频"})
                return
            ctype = self.headers.get("Content-Type") or ""
            token = ensure_token()
            req = urllib.request.Request(
                f"{ASTRBOT}/api/plug/{PLUGIN_WEB}/voice/stt", data=raw,
                headers={"Content-Type": ctype, "Accept": "application/json",
                         "Authorization": "Bearer " + token}, method="POST")
            with urllib.request.urlopen(req, timeout=180) as resp:
                out = json.loads(resp.read().decode("utf-8-sig"))
            self._send(200, out)
        except urllib.error.HTTPError as exc:  # noqa: PERF203
            body = exc.read().decode("utf-8", "replace")[:300]
            self._send(200, {"status": "error", "message": f"HTTP {exc.code} {body}"})
        except Exception as exc:  # noqa: BLE001
            self._send(200, {"status": "error", "message": str(exc)})

    def _cover_api(self):
        """POST /api/voice/cover —— {audio_base64} 转成 RVC 翻唱，回二进制 wav。"""
        body = self._read_body() or {}
        b64 = str(body.get("audio") or "")
        model = str(body.get("model") or COVER_MODEL).strip() or COVER_MODEL
        if not b64:
            self._send(400, {"status": "error", "message": "没收到录音"})
            return
        try:
            raw = base64.b64decode(b64.split(",")[-1])
        except Exception as exc:  # noqa: BLE001
            self._send(400, {"status": "error", "message": f"录音解不开：{exc}"})
            return
        if len(raw) > 60 * 1024 * 1024:
            self._send(413, {"status": "error", "message": "录音太大了"})
            return
        try:
            boundary = "----shihai" + os.urandom(12).hex()
            buf = bytearray()

            def field(name, value):
                buf.extend(f"--{boundary}\r\n".encode())
                buf.extend(f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode())
                buf.extend(str(value).encode())
                buf.extend(b"\r\n")

            field("model", model)
            field("index_rate", "0.75")
            field("protect", "0.25")
            buf.extend(f"--{boundary}\r\n".encode())
            buf.extend(b'Content-Disposition: form-data; name="audio"; filename="in.wav"\r\n')
            buf.extend(b"Content-Type: audio/wav\r\n\r\n")
            buf.extend(raw)
            buf.extend(b"\r\n")
            buf.extend(f"--{boundary}--\r\n".encode())

            req = urllib.request.Request(
                COVER_BASE + "/cover", data=bytes(buf),
                headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
                method="POST")
            with urllib.request.urlopen(req, timeout=300) as resp:
                out = resp.read()
            if not out:
                raise RuntimeError("翻唱服务回了空音频")
            mime = "audio/wav" if out[:4] == b"RIFF" else "audio/mpeg"
            data_uri = f"data:{mime};base64," + base64.b64encode(out).decode("ascii")
            self._send(200, {"status": "ok", "audio": data_uri, "mime": mime,
                             "bytes": len(out), "model": model})
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", "replace")[:300]
            self._send(200, {"status": "error", "message": f"翻唱服务 HTTP {exc.code}: {body}"})
        except Exception as exc:  # noqa: BLE001
            self._send(200, {"status": "error", "message": f"翻唱没成：{exc}"})

    def do_GET(self):
        if not self._check_access():
            self._send(401, {"status": "error", "message": "unauthorized"})
            return
        path = self.path.split("?")[0]
        if path in ("/", "/index.html"):
            if not HTML_FILE.exists():
                self._send(500, {"status": "error", "message": "找不到观测台 HTML"})
                return
            raw = HTML_FILE.read_bytes()
            self._send(200, raw, "text/html; charset=utf-8")
            return
        if path in ("/nebula", "/nebula.html"):
            neb = BASE / "记忆星云.html"
            if not neb.exists():
                self._send(404, {"status": "error", "message": "找不到星云页"})
                return
            self._send(200, neb.read_bytes(), "text/html; charset=utf-8")
            return
        if path == "/favicon.ico":
            self._send(204, b"", "image/x-icon")
            return
        if path in ("/chat", "/chat.html"):
            chat = BASE / "chat.html"
            if not chat.exists():
                self._send(404, {"status": "error", "message": "找不到聊天页"})
                return
            self._send(200, chat.read_bytes(), "text/html; charset=utf-8")
            return
        if path == "/api/chat/history":
            with CHAT_LOCK:
                data = _chat_load()
            # 2026-11-20 鑫鑫定：聊天记录跨天不再清空。
            # 原来这里是 if data["date"] != 今天: 整份丢成空列表，
            # 于是前一天聊完，第二天一点进去就是白的，看着像「什么都没存」。
            # 现在只把 date 当作「最后一次写入是哪天」，不再拿它当清空开关。
            if data.get("date") != _today():
                data["date"] = _today()
            try:
                _, payload = call_plugin("GET", "state")
                e = ((payload or {}).get("state") or {}).get("e") or {}
                # 与 _mood_brief 同一判据：低值不报具体情绪，前端保持默认的「在这儿呢」
                mood = _dom_mood(e)[1]
            except Exception:  # noqa: BLE001
                mood = ""
            self._send(200, {"status": "ok", "date": data.get("date"),
                             "items": (data.get("items") or [])[-200:], "mood": mood})
            return
        if path.startswith("/assets/"):
            target = (BASE / path.lstrip("/")).resolve()
            if BASE.resolve() in target.parents and target.is_file():
                ctype = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
                self._send(200, target.read_bytes(), ctype)
            else:
                self._send(404, {"status": "error", "message": "not found"})
            return
        if path in ("/api/ping", "/ping"):
            self._send(200, {"code": 0, "msg": "pong"})
            return
        if path == "/api/state":
            try:
                status, payload = call_plugin("GET", "state")
                self._send(200, {"status": "ok", "link": "astrbot", "payload": payload})
            except Exception as e:  # noqa: BLE001
                self._send(200, {"status": "error", "link": "down", "message": str(e)})
            return
        if path == "/api/events":
            rows = []
            try:
                trace = ROOT / "data" / "plugin_data" / "shihai" / "guard_trace.jsonl"
                if trace.exists():
                    with open(trace, "r", encoding="utf-8-sig") as fh:
                        for line in fh.readlines()[-40:]:
                            line = line.strip()
                            if not line:
                                continue
                            try:
                                rows.append(json.loads(line))
                            except ValueError:
                                continue
                self._send(200, {"status": "ok", "rows": rows})
            except Exception as e:  # noqa: BLE001
                self._send(200, {"status": "error", "message": str(e), "rows": rows})
            return
        if path == "/api/logs":
            try:
                rows = _log_rows(160)
                self._send(200, {"status": "ok", "rows": rows, "file": LOG_FILE.name})
            except Exception as e:  # noqa: BLE001
                self._send(200, {"status": "error", "message": str(e), "rows": []})
            return
        if path == "/api/link":
            try:
                self._send(200, {"status": "ok", "link": _link_state()})
            except Exception as e:  # noqa: BLE001
                self._send(200, {"status": "error", "message": str(e)})
            return
        if path == "/api/filter_stats":
            self._send(200, {"status": "ok", "filter": SMS_FILTER.snapshot()})
            return
        if path == "/api/memories":
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            q = qs.get("q", [""])[0]
            sort = qs.get("sort", ["created"])[0]
            try:
                limit = min(100, max(1, int(qs.get("limit", ["30"])[0])))
                offset = max(0, int(qs.get("offset", ["0"])[0]))
            except ValueError:
                limit, offset = 30, 0
            try:
                total, page = _memory_items(q, limit, offset, sort)
                self._send(200, {"status": "ok", "total": total,
                                  "count": len(page), "offset": offset, "items": page})
            except Exception as e:  # 文件被占用/损坏时返回错误而非 500
                self._send(200, {"status": "error", "message": str(e),
                                  "total": 0, "items": []})
            return
        if path == "/api/graph":
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            try:
                mn = min(6000, max(200, int(qs.get("nodes", ["2500"])[0])))
                me = min(20000, max(200, int(qs.get("edges", ["5000"])[0])))
            except ValueError:
                mn, me = 2500, 5000
            try:
                self._send(200, {"status": "ok", **_graph_payload(mn, me)})
            except Exception as e:  # 文件被占用/损坏时给空图而不是 500
                self._send(200, {"status": "error", "message": str(e),
                                 "nodes": [], "edges": [], "stats": {}})
            return
        if path == "/api/cron_defaults":
            self._send(200, {"status": "ok", "session": _default_session()})
            return
        if path == "/api/tasks":
            try:
                self._send(200, {"status": "ok", "data": _read_json_file(TASKS_FILE)})
            except Exception as e:  # noqa: BLE001
                self._send(200, {"status": "error", "message": str(e), "data": {"tasks": []}})
            return
        if path == "/api/task_context":
            try:
                self._send(200, {"status": "ok", "data": _read_json_file(TASK_CONTEXT_FILE)})
            except Exception as e:  # noqa: BLE001
                self._send(200, {"status": "error", "message": str(e), "data": {}})
            return
        if path == "/api/cron/jobs":
            query = urllib.parse.urlparse(self.path).query
            try:
                code, data = call_dashboard("GET", "/api/cron/jobs", query=query)
                self._send(200, data)
            except Exception as e:  # noqa: BLE001
                self._send(200, {"status": "error", "message": str(e), "data": []})
            return
        if path == "/api/persona":
            try:
                code, data = call_dashboard("GET", "/api/persona/list")
                self._send(200, data)
            except Exception as e:  # noqa: BLE001
                self._send(200, {"status": "error", "message": str(e), "data": []})
            return
        self._send(404, {"status": "error", "message": "not found"})

    def do_POST(self):
        if not self._check_access():
            self._send(401, {"status": "error", "message": "unauthorized"})
            return
        path = self.path.split("?")[0]
        if path in ("/api/ingest", "/sms"):
            try:
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length).decode("utf-8") if length else ""
                body = json.loads(raw or "{}")
            except Exception:  # noqa: BLE001
                body = {}
            frm = str(
                body.get("from") or body.get("sender") or
                body.get("phone") or body.get("FROM_NUM") or ""
            ).strip()
            content = str(
                body.get("text") or body.get("msg") or body.get("content") or
                body.get("message") or body.get("SMS_TXT") or ""
            ).strip()
            if not content:
                self._send(200, {"code": 1, "msg": "empty"})
                return
            if SMS_FILTER.enabled():
                ok, reason, content = SMS_FILTER.check(frm, content)
                if not ok:
                    self._send(200, {"code": 2, "msg": "filtered", "reason": reason})
                    return
            line = f"收到来自 {frm} 的短信：{content}" if frm else f"收到短信：{content}"
            _append_action_log(line)
            self._send(200, {"code": 0, "msg": "ok"})
            return
        if path == "/api/cron/jobs":
            try:
                code, data = call_dashboard("POST", "/api/cron/jobs", self._read_body())
                self._send(200, data)
            except Exception as e:  # noqa: BLE001
                self._send(200, {"status": "error", "message": str(e)})
            return
        if path == "/api/persona/update":
            try:
                code, data = call_dashboard("POST", "/api/persona/update", self._read_body())
                self._send(200, data)
            except Exception as e:  # noqa: BLE001
                self._send(200, {"status": "error", "message": str(e)})
            return
        if path == "/api/task_context":
            ok, msg, merged = _update_task_context(self._read_body() or {})
            self._send(200, {"status": "ok" if ok else "error",
                              "message": msg, "data": merged})
            return
        if path == "/api/chat":
            self._chat_api()
            return
        if path == "/api/voice/stt":
            self._stt_api()
            return
        if path == "/api/voice/speak":
            self._voice_api("speak")
            return
        if path == "/api/voice/sing":
            self._voice_api("sing")
            return
        if path == "/api/voice/cover":
            self._cover_api()
            return
        if path != "/api/control":
            self._send(404, {"status": "error", "message": "not found"})
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
        except Exception:  # noqa: BLE001
            body = {}
        try:
            status, payload = call_plugin("POST", "cmd", body)
            self._send(200, {"status": "ok", "payload": payload})
        except Exception as e:  # noqa: BLE001
            self._send(200, {"status": "error", "message": str(e)})
            return

    def do_PATCH(self):
        if not self._check_access():
            self._send(401, {"status": "error", "message": "unauthorized"})
            return
        path = self.path.split("?")[0]
        m = re.match(r"^/api/cron/jobs/(?P<jid>[^/]+)$", path)
        if not m:
            self._send(404, {"status": "error", "message": "not found"})
            return
        try:
            code, data = call_dashboard(
                "PATCH", f"/api/cron/jobs/{urllib.parse.quote(m.group('jid'))}",
                self._read_body())
            self._send(200, data)
        except Exception as e:  # noqa: BLE001
            self._send(200, {"status": "error", "message": str(e)})

    def do_DELETE(self):
        if not self._check_access():
            self._send(401, {"status": "error", "message": "unauthorized"})
            return
        path = self.path.split("?")[0]
        m = re.match(r"^/api/cron/jobs/(?P<jid>[^/]+)$", path)
        if not m:
            self._send(404, {"status": "error", "message": "not found"})
            return
        try:
            code, data = call_dashboard(
                "DELETE", f"/api/cron/jobs/{urllib.parse.quote(m.group('jid'))}")
            self._send(200, data)
        except Exception as e:  # noqa: BLE001
            self._send(200, {"status": "error", "message": str(e)})


def main():
    if not CONFIG_FILE.exists():
        raise SystemExit(f"找不到 AstrBot 配置：{CONFIG_FILE}")
    print(f"[识海控制台] 服务地址 http://{HOST}:{PORT}/")
    print(f"[识海控制台] 数据来源 {ASTRBOT}/api/plug/{PLUGIN}/state")
    ThreadingHTTPServer((HOST, PORT), Handler).serve_forever()


if __name__ == "__main__":
    main()
