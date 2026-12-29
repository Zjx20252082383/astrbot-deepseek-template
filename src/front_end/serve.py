# -*- coding: utf-8 -*-
"""小鱼心智控制台的本地后端。

做两件事：
1. 把观测台 HTML 从 http://127.0.0.1:6191/ 提供出去（避免 file:// 打不开 fetch）；
2. 作为 AstrBot 的反向代理：登录拿 dashboard JWT，再把 /api/plug/astrbot_plugin_shihai/{state,cmd}
    转发给真正在跑的心智核。前端只跟本进程说话，数据永远来自同一个 engine 实例。

用法：python serve.py （然后浏览器打开 http://127.0.0.1:6191/）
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

# 手机棋盘：规则/算度复用插件里的 modules/chess.py，这里只是薄薄一层接口。
# 它坏了不能拖垮整个控制台，于是失败只降级成「棋局不可用」。
try:
    import chess_service as _chess
    _CHESS_ERR = ""
except Exception as _chess_exc:  # noqa: BLE001
    _chess = None
    _CHESS_ERR = str(_chess_exc)

BASE = Path(__file__).resolve().parent


def _find_root(start: Path) -> Path:
    """仓库根：往上找同时有 config/ 与 data/ 的那一层。

    不能再写 BASE.parent（会停在 src/）。以后布局再动只改这一处。

"""
    for p in [start, *start.parents]:
        if (p / "config").is_dir() and (p / "data").is_dir():
            return p
    return start.parent


ROOT = _find_root(BASE)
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
    """把一条外部事件按核心摄入格式追加到 action_log.jsonl（每行一个 JSON）。
"""
    text = (text or "").strip()
    if not text:
        return
    entry = {"text": text, "ts": float(now or time.time())}
    with _ingest_lock:
        ACTION_LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
        with open(ACTION_LOG_FILE, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")


FILTER_STATS_FILE = BASE / "sms_filter_stats.json"
_URL_RE = re.compile(r"https?://[^\s]+|www\.[^\s]+", re.IGNORECASE)
_DEFAULT_VERIFY_KW = ["验证码", "校验码", "动态码", "安全码", "验证代码", "短信码", "口令", "取件码"]
_DEFAULT_MARKETING_KW = ["退订", "回T", "回TD", "回N", "回t", "拒收", "免打扰", "拒绝接收"]
# 快递短信长得就像验证码（「取件码」+4~8 位数字），命中 verification 规则就会被
# 静默丢掉——而被丢掉的恰恰是最该提醒的一类。命中快递特征时跳过验证码/营销规则。
_EXPRESS_HINT_RE = re.compile(
    r"(取件码|提货码|取货码|领件码|快递|包裹|驿站|丰巢|菜鸟|快递柜|"
    r"顺丰|京东物流|中通|圆通|申通|韵达|邮政|EMS|ems|极兔|德邦|丹鸟|百世)")


class SmsFilter:
    """纯规则、无 LLM、无外部依赖的短信前置过滤。线程安全，计数持久化。
"""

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
        """返回 (是否放行, 原因, 可能截断后的正文)。调用方已确认 enabled。
"""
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

            # 快递短信走自己的通道：不能被当成验证码/营销短信丢掉
            express_like = bool(_EXPRESS_HINT_RE.search(content))

            v = self.cfg.get("verification", {})
            if v.get("enabled", True) and not express_like:
                kws = v.get("keywords", _DEFAULT_VERIFY_KW)
                if any(k in content for k in kws) and self._digit_re.search(content):
                    return self._drop("verification", sender, content)

            mk = self.cfg.get("marketing", {})
            if mk.get("enabled", True) and not express_like:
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

# ---------- 短信落账：让 /api/ingest 收到的短信真的进待办链路 ----------
# 不提醒，所以"快递短信一条没提醒"。现在按信使插件同一套字段落进
# sms_records.json，行为插件的 task_engine.ingest_sms 下一轮就会建成待办。
SMS_RECORDS_FILE = DATA_ROOT / "data" / "plugin_data" / "shihai_sms" / "sms_records.json"
_SMS_LOCK = threading.Lock()
_SMS_KEEP_DAYS = 30
_SMS_MAX_RECORDS = 500
_SMS_PICKUP_RE = re.compile(
    r"(?:取件码|提货码|取货码|领件码|凭码|取件号)[码号:：\s]*([0-9A-Za-z\-]{3,15})")
_SMS_PICKUP_DASH_RE = re.compile(r"(?<![0-9A-Za-z])([0-9]{1,3}-[0-9]{1,2}-[0-9]{2,5})(?![0-9A-Za-z])")
_SMS_WAYBILL_RE = re.compile(r"(?<![0-9A-Za-z])([A-Z]{2,4}[0-9]{10,15})(?![0-9A-Za-z])")
_SMS_CARRIER_RE = re.compile(
    r"(顺丰|京东|中通|圆通|申通|韵达|邮政|EMS|ems|极兔|德邦|丹鸟|"
    r"宅急送|跨越|百世)")
# 驿站/柜子单独一组：它说明"放哪儿"，不是承运商。
# 承运商被写成了"菜鸟"，快递公司整个丢了。
_SMS_STATION_RE = re.compile(r"(菜鸟驿站|丰巢智能柜|丰巢|快递超市|快递柜|驿站)")
_SMS_PLACE_RE = re.compile(
    r"(?:菜鸟驿站|丰巢智能柜|丰巢|快递超市|快递柜|驿站)"
    r"(?:[（(][^）)]{0,12}[）)])?"
    r"(?:[\u4e00-\u9fff]{0,6}[店柜站点])?")
_SMS_TAIL_RE = re.compile(r"1[3-9]\d{9}|(1[3-9]\d)[*]{4}(\d{4})")
_SMS_STATUS_RULES = (
    (re.compile(r"已签收|签收成功|已领取|已取出|已收货"), "已签收"),
    (re.compile(r"正在派送|派送中|即将派送|派件|送货上门|即将送达|马上就到"), "派送中"),
    (re.compile(r"已到|已存放|已投入|已放至|已放入|待取件|请及时领取|代收点|自提柜|驿站"), "到站待取"),
    (re.compile(r"运输中|转运|已发货|已揽收|揽件|运送"), "运输中"),
)


def _sms_express_of(text: str):
    """按信使插件同一套规则判快递：取件码/单号/状态至少两类证据。
"""
    if not text:
        return None
    m_carrier = _SMS_CARRIER_RE.search(text)
    m_station = _SMS_STATION_RE.search(text)
    m_waybill = _SMS_WAYBILL_RE.search(text)
    m_pickup = _SMS_PICKUP_RE.search(text)
    pickup = m_pickup.group(1) if m_pickup else ""
    if not pickup:
        m_dash = _SMS_PICKUP_DASH_RE.search(text)
        if m_dash and (m_carrier or m_station):
            pickup = m_dash.group(1)
    status = ""
    for pat, name in _SMS_STATUS_RULES:
        if pat.search(text):
            status = name
            break
    if not (pickup or (m_waybill and status)
            or ((m_carrier or m_station) and (pickup or m_waybill or status))):
        return None
    m_place = _SMS_PLACE_RE.search(text)
    m_tail = _SMS_TAIL_RE.search(text)
    tail = ""
    if m_tail:
        digits = re.sub(r"\D", "", m_tail.group(0))
        tail = digits[-4:] if len(digits) >= 4 else m_tail.group(0)
    return {
        "carrier": m_carrier.group(1) if m_carrier else (m_station.group(1) if m_station else "快递"),
        "waybill": m_waybill.group(1) if m_waybill else "",
        "pickup": pickup,
        "status": status or "有新消息",
        "phone_tail": tail,
        "place": m_place.group(0) if m_place else "",
        "summary": re.sub(r"\s+", " ", text).strip()[:200],
    }


def _sms_ingest(frm: str, content: str, ts: float | None = None) -> dict:
    """把一条短信落进信使插件的账本，返回 {ok, express}。
"""
    import hashlib

    now = float(ts or time.time())
    # 去重键与信使插件保持一致（同一分钟同发件人同正文算同一条），
    # 否则两条通道各写一行，任务引擎会建出两张同码的待办。
    dedup = hashlib.md5(f"{frm}|{content}|{int(now) // 60}".encode("utf-8")).hexdigest()
    express = _sms_express_of(content)
    rec = {
        "dedup": dedup,
        "ts": int(now),
        "time": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now)),
        "sender": (frm or "").strip(),
        "text": content,
        "express": express,
    }
    with _SMS_LOCK:
        rows = []
        try:
            if SMS_RECORDS_FILE.exists():
                rows = json.loads(SMS_RECORDS_FILE.read_text(encoding="utf-8-sig")) or []
        except (OSError, ValueError):
            rows = []
        if any(r.get("dedup") == dedup for r in rows if isinstance(r, dict)):
            return {"ok": False, "express": express, "reason": "duplicate"}
        rows.append(rec)
        cutoff = now - _SMS_KEEP_DAYS * 86400
        rows = [r for r in rows if isinstance(r, dict) and float(r.get("ts") or 0) >= cutoff]
        rows = rows[-_SMS_MAX_RECORDS:]
        try:
            SMS_RECORDS_FILE.parent.mkdir(parents=True, exist_ok=True)
            _write_json_atomic(SMS_RECORDS_FILE, rows)
        except OSError as exc:
            return {"ok": False, "express": express, "reason": f"写不进账本：{exc}"}
    return {"ok": True, "express": express}


def _read_tail(path: Path, limit: int = 400) -> list[str]:
    """按字节倒着读，避免把 19MB 的全量日志读进内存。
"""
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
    """日志常带插件内部旧模块名，展示前统一改写。
"""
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
    """数一下有多少条已建立的连接到该端口：反向 ws 里就是 QQ 侧真的连上来了。
"""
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


def call_plugin(method: str, tail: str, body=None, plugin: str | None = None,
                timeout: float = 0):
    """tail = 'state' | 'action' | ...；plugin 默认走老前缀，新能力传 PLUGIN_WEB。

    401 时刷新 token 重试一次。timeout 传 0 用默认 8 秒；往 QQ 注话这类
    要等 AstrBot 事件循环喘口气的调用，得自己把超时放宽。

"""
    plug = plugin or PLUGIN
    url = f"{ASTRBOT}/api/plug/{plug}/{tail}"
    for attempt in (0, 1):
        token = ensure_token(force=attempt == 1)
        try:
            return _http_json(method, url, body, token,
                              timeout=timeout or 8)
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
# 单独一个 jsonl，不混进 chat_history，免得 App 聊天页被另一端的记录灌满。
BRIDGE_FILE = BASE / "dshgo_memory.jsonl"
BRIDGE_LOCK = threading.Lock()
BRIDGE_KEEP = 2000            # 只留最近 2000 行，再老的丢掉
RELEASES_DIR = ROOT / "releases"
DL_ALLOW = {"dsh-go-1.3.0-arm64.apk", "SHA256SUMS", "dshgo-memory-bridge.md"}


def _dl_index_html() -> bytes:
    """打开 /dl/ 就是一页下载入口：手机上点一下就能存，省得再复制长链接。
"""
    import html
    items = []
    for name in sorted(DL_ALLOW):
        f = RELEASES_DIR / name
        exists = f.is_file()
        size = f"{f.stat().st_size / 1048576:.1f} MB" if exists else "缺失"
        items.append(
            f'<li><a href="/dl/{html.escape(name)}">{html.escape(name)}</a>'
            f'<span class="s">{size}</span></li>'
            if exists else
            f'<li class="x">{html.escape(name)}<span class="s">{size}</span></li>')
    page = ("<!doctype html><meta charset=utf-8>"
            "<meta name=viewport content='width=device-width,initial-scale=1'>"
            "<title>识海 · 下载</title>"
            "<style>body{font:16px/1.6 system-ui;margin:0;padding:24px 16px;"
            "background:#f6f9ff;color:#223}li{list-style:none;margin:10px 0}"
            "a{color:#2f6ae0;text-decoration:none}.s{color:#7b8aa3;font-size:13px;"
            "margin-left:10px}.x{color:#98a3b5}</style>"
            "<h2>识海 · 文件下载</h2><ul>" + "".join(items) + "</ul>")
    return page.encode("utf-8")
CHAT_LOCK = threading.Lock()
CHAT_MAX = 24                     # 每次带给模型的最近条数

# ---------- 头像：聊天页里改，改完所有气泡一起换 ----------
# 两张图落在 front_end/assets/avatars/ 下，遍历 /assets/ 的静态路由就能取到；
# 手机端上传的是 canvas 压过的 256~512 px PNG，只认 PNG 魔数，别塞别的东西进来。
AVATAR_DIR = BASE / "assets" / "avatars"
AVATAR_NAMES = {"bot": "bot.png", "me": "me.png"}      # bot=她，me=鑫鑫自己
VOICE_DIR = BASE / "assets" / "voice"                  # 她的语音条落盘，历史里只留 URL
AVATAR_MAX_BYTES = 3_000_000


# ---------- 悬浮球提醒队列：早报、课表、快递都从这儿下发 ----------
# 手机端拿不到 FCM，所以走"手机来问、后端给新条目"的轻量推送；
# 队列只在内存里，serve 重启就清空，够当天提醒用。
NOTICES: list = []
NOTICE_LOCK = threading.Lock()
NOTICE_MAX = 50
NOTICE_KEEP = 3 * 24 * 3600


def _notice_push(title: str, body: str, expr: str = "") -> dict:
    now = int(time.time())
    item = {"id": f"{now}-{os.urandom(2).hex()}", "title": title,
            "body": body, "expr": expr, "ts": now}
    with NOTICE_LOCK:
        NOTICES.append(item)
        del NOTICES[:-NOTICE_MAX]
    return item


def _notice_since(since: int) -> tuple[list, int]:
    now = int(time.time())
    with NOTICE_LOCK:
        items = [dict(n) for n in NOTICES
                 if int(n.get("ts") or 0) > since
                 and now - int(n.get("ts") or 0) <= NOTICE_KEEP]
    return items, now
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

# ---------- 手机 ⇄ QQ 同一条上下文 ----------
# 手机上的聊天不再自己拼人格直接调模型，而是经 astrbot_plugin_desk_bridge 注入一条
# 「来自 owner 的 QQ 私聊消息」，人设/记忆/上下文与 QQ 里那条完全同一份。
DESK_PLUGIN = "astrbot_plugin_desk_bridge"
DESK_TIMEOUT = 150
CHAT_VIA_QQ = str(_scfg.get("chat_via_qq", "1")).strip().lower() not in ("0", "false", "no", "off")
# 识图默认纯本地：截图只在本机读，不往云端/QQ 送。设为 0 才回旧链路。
VISION_LOCAL_ONLY = str(_scfg.get("vision_local_only", "1")).strip().lower() not in (
    "0", "false", "no", "off")
DESK_LOCK = threading.Lock()
DESK_PENDING: dict[str, dict] = {}

# ---------- 小满 → 手机：指令通道 ----------
# 手机端（FloatingService）每 2 秒来问一次「有活吗」，电脑这边把动作排进队列，
# 拿到回执再给调用方（AstrBot 的 phone_control 工具）。反过来让电脑连手机开端口
# 不可行：小米会冻后台，Tailscale 一断就失联，所以只走手机主动拉。
PHONE_ALLOWED = {"tap", "swipe", "back", "home", "open", "long_press", "key",
                 "set_alarm", "open_url", "look"}
PHONE_QUEUE: list = []
PHONE_PENDING: dict[str, dict] = {}
PHONE_LOCK = threading.Lock()
PHONE_MAX_QUEUE = 6           # 堆到 6 条还没执行就别再塞，防模型连点刷屏
PHONE_WAIT = 45.0             # 调用方最多等这么久（手机 2 秒一轮，正常 3 秒内回）
PHONE_TASK_TTL = 90           # 一条指令过了 90 秒还没被取走就作废
# 手机最近一次来拉指令的时间，判断「在不在线」。落盘，免得一重启就问"手机从没来过"。
PHONE_SEEN_FILE = DATA_ROOT / "data" / "plugin_data" / "shihai_phone" / "last_seen.txt"
_PHONE_SEEN_WRITTEN = [0.0]


def _phone_seen_load() -> float:
    try:
        return float(PHONE_SEEN_FILE.read_text(encoding="utf-8").strip() or 0)
    except Exception:  # noqa: BLE001
        return 0.0


def _phone_seen_touch(ts: float) -> None:
    """十秒才落一次盘：轮询是 2 秒一轮，每轮都写会把磁盘刷坏。
"""
    if ts - _PHONE_SEEN_WRITTEN[0] < 10:
        return
    _PHONE_SEEN_WRITTEN[0] = ts
    try:
        PHONE_SEEN_FILE.parent.mkdir(parents=True, exist_ok=True)
        PHONE_SEEN_FILE.write_text(str(int(ts)), encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass


PHONE_LAST_SEEN = [_phone_seen_load()]
PHONE_STATS = {"sent": 0, "ok": 0, "err": 0, "last_err": ""}


def _phone_clamp(v, lo: float, hi: float, default=None):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, f))


def _phone_prepare(action: str, args: dict | None) -> dict:
    """把动作校验成手机端能直接执行的样子；不认识的动作直接拒。
"""
    if action not in PHONE_ALLOWED:
        raise ValueError(f"不认识的动作 {action}；只支持 {sorted(PHONE_ALLOWED)}")
    a = dict(args or {})
    if action in ("tap", "long_press"):
        x = _phone_clamp(a.get("x"), 0.0, 1.0)
        y = _phone_clamp(a.get("y"), 0.0, 1.0)
        if x is None or y is None:
            raise ValueError("tap/long_press 要 x、y，都是 0~1 的屏幕比例")
        out = {"x": x, "y": y}
        if action == "long_press":
            out["ms"] = int(_phone_clamp(a.get("ms"), 200, 3000, 600) or 600)
        return out
    if action == "swipe":
        vals = {k: _phone_clamp(a.get(k), 0.0, 1.0) for k in ("x1", "y1", "x2", "y2")}
        if any(v is None for v in vals.values()):
            raise ValueError("swipe 要 x1、y1、x2、y2，都是 0~1 的屏幕比例")
        vals["ms"] = int(_phone_clamp(a.get("ms"), 50, 3000, 320) or 320)
        return vals
    if action == "open":
        q = str(a.get("app") or a.get("name") or "").strip()
        if not q:
            raise ValueError("open 要 app：应用名或包名")
        return {"app": q[:40]}
    if action == "set_alarm":
        hour = _phone_clamp(a.get("hour"), 0, 23)
        minute = _phone_clamp(a.get("minute"), 0, 59, 0)
        if hour is None:
            raise ValueError("set_alarm 要 hour（0~23），可以再给 minute、label")
        return {"hour": int(hour), "minute": int(minute or 0),
                "label": str(a.get("label") or "")[:30],
                "skip_ui": bool(a.get("skip_ui", True))}
    if action == "open_url":
        url = str(a.get("url") or "").strip()
        if not url:
            raise ValueError("open_url 要 url：一个 deeplink 或网页地址")
        if "://" not in url and not url.startswith(("http", "https")):
            raise ValueError("open_url 的地址要带协议头，比如 https://… 或 douyin://…")
        return {"url": url[:800]}
    if action == "look":
        # 「按需看一眼」：不常开轮询，只在被叫到时读一次控件文字（标题/按钮/列表）。
        return {}

    if action == "read":


        raise ValueError("read 已关闭：要读一次界面文字请用 look")
    if action == "key":
        k = str(a.get("key") or "").strip().lower()
        keys = {"back": "back", "home": "home", "recents": "recents",
                "notifications": "notifications"}
        if k not in keys:
            raise ValueError("key 只认 back / home / recents / notifications")
        return {"key": keys[k]}
    return {}


def _phone_enqueue(action: str, args: dict | None, note: str = "",
                   wait: float = PHONE_WAIT) -> dict:
    spec = _phone_prepare(action, args)
    tid = os.urandom(6).hex()
    slot = {"ev": threading.Event(), "ok": None, "detail": None,
            "taken": False, "created": time.time()}
    task = {"id": tid, "action": action, "args": spec,
            "note": (note or "")[:200], "ts": time.time()}
    with PHONE_LOCK:
        PHONE_QUEUE[:] = [t for t in PHONE_QUEUE
                         if time.time() - float(t.get("ts") or 0) <= PHONE_TASK_TTL]
        if len(PHONE_QUEUE) >= PHONE_MAX_QUEUE:
            return {"status": "error",
                    "message": "手机那边还堆着 6 条指令没执行，先等一等再发"}
        PHONE_QUEUE.append(task)
        PHONE_PENDING[tid] = slot
        PHONE_STATS["sent"] = PHONE_STATS.get("sent", 0) + 1
        pending = len(PHONE_QUEUE)
    if wait <= 0:
        return {"status": "queued", "id": tid, "pending": pending}
    slot["ev"].wait(max(1.0, min(120.0, wait)))
    took = slot.get("taken")
    ok = slot.get("ok")
    detail = slot.get("detail")
    with PHONE_LOCK:
        PHONE_PENDING.pop(tid, None)
        PHONE_QUEUE[:] = [t for t in PHONE_QUEUE if t.get("id") != tid]
    if ok is None:
        if not took:
            return {"status": "timeout", "id": tid,
                    "message": "手机没来取这条指令：Tailscale 断了，或者 App 被系统冻住了"}
        return {"status": "timeout", "id": tid,
                "message": "手机取走了但没回执：多半是无障碍服务没开，或者执行时崩了"}
    return {"status": "ok" if ok else "error", "id": tid,
            "ok": bool(ok), "detail": detail or ""}


def _phone_take(wait: float = 2.0) -> dict | None:
    """手机端来拉一条指令；没活就挂 2 秒再回，省得空转烧电。
"""
    deadline = time.time() + max(0.0, min(10.0, wait))
    while True:
        with PHONE_LOCK:
            PHONE_QUEUE[:] = [t for t in PHONE_QUEUE
                             if time.time() - float(t.get("ts") or 0) <= PHONE_TASK_TTL]
            if PHONE_QUEUE:
                task = PHONE_QUEUE.pop(0)
                slot = PHONE_PENDING.get(task["id"])
                if slot is not None:
                    slot["taken"] = True
                PHONE_LAST_SEEN[0] = time.time()
                _phone_seen_touch(PHONE_LAST_SEEN[0])
                return task
        if time.time() >= deadline:
            PHONE_LAST_SEEN[0] = time.time()
            _phone_seen_touch(PHONE_LAST_SEEN[0])
            return None
        time.sleep(0.12)


def _phone_finish(tid: str, ok: bool, detail: str = "") -> bool:
    with PHONE_LOCK:
        slot = PHONE_PENDING.get(tid)
        PHONE_STATS["ok" if ok else "err"] = PHONE_STATS.get("ok" if ok else "err", 0) + 1
        if not ok:
            PHONE_STATS["last_err"] = str(detail)[:200]
    if slot is None:
        return False
    slot["ok"] = bool(ok)
    slot["detail"] = str(detail)[:1000]
    slot["ev"].set()
    return True


def _douyin_board(limit: int = 20) -> dict:
    """她跟抖音那边的往来：刷过什么、回过谁的评论、发过什么作品。

    三块数据不在同一处：浏览在 shihai/douyin_watch.json，回过的评论和发的作品
    在 data/douyin_media 下。手机端一次拿全，省得页面上拼三个请求。
"""
    pdir = ROOT / "data" / "plugin_data" / "shihai"
    mdir = ROOT / "data" / "douyin_media"

    watched = []
    try:
        d = json.loads((pdir / "douyin_watch.json").read_text(encoding="utf-8"))
        for it in (d.get("items") or [])[-limit:]:
            at = float(it.get("at") or 0)
            watched.append({
                "t": time.strftime("%m-%d %H:%M", time.localtime(at)) if at else "",
                "keyword": str(it.get("keyword") or ""),
                "kind": "搜索" if str(it.get("kind") or "") == "search" else "推荐",
                "tags": [str(x) for x in (it.get("tags") or [])][:8],
                "briefs": [str(x) for x in (it.get("briefs") or [])][:12],
                "ids": [str(x) for x in (it.get("ids") or [])][:12],
                "off_target": bool(it.get("off_target")),
                "shot": str(it.get("shot") or ""),
            })
    except Exception as exc:  # noqa: BLE001 - 台账没生成过就显示空，不影响别的块
        print(f"[douyin] 读浏览台账失败: {exc}")

    replied = []
    try:
        rows = json.loads((mdir / "replied_comments.json").read_text(encoding="utf-8"))
        for r in (rows or [])[-limit:]:
            ts = float(r.get("ts") or 0)
            replied.append({
                "t": time.strftime("%m-%d %H:%M", time.localtime(ts)) if ts else "",
                "name": str(r.get("name") or ""),
                "orig": str(r.get("orig") or "")[:160],
                "reply": str(r.get("reply") or "")[:160],
            })
    except Exception:  # noqa: BLE001
        pass

    posts = []
    try:
        last = json.loads((mdir / ".last_post.json").read_text(encoding="utf-8"))
        posts.append({"t": "", "file": "", "title": str(last.get("title") or ""),
                      "caption": str(last.get("caption") or ""),
                      "kind": str(last.get("kind") or "")})
        for p in sorted(mdir.glob("post_*.png"), key=lambda x: x.stat().st_mtime)[-limit:]:
            mt = p.stat().st_mtime
            posts.append({"t": time.strftime("%m-%d %H:%M", time.localtime(mt)),
                          "file": p.name})
    except Exception:  # noqa: BLE001
        pass

    return {"status": "ok", "watched": watched, "replied": replied, "posts": posts}


def _phone_status() -> dict:
    with PHONE_LOCK:
        pending = len(PHONE_QUEUE)
        seen = PHONE_LAST_SEEN[0]
        stats = dict(PHONE_STATS)
    ago = int(time.time() - seen) if seen else -1
    return {"status": "ok", "pending": pending, "last_seen": int(seen), "ago": ago,
            "phone_online": bool(seen) and ago < 30, "stats": stats}


def _bridge_chat(text: str, timeout: int = DESK_TIMEOUT, image_path: str = "") -> dict:
    """把一句话注入 QQ 私聊会话，等她的回复经 /api/desk_reply 回来。

    image_path 给的是本机绝对路径：桥插件会把它当成 QQ 私聊里的那张图一起注入，
    所以手机发截图问「这是什么」时，也是她本人在看、在答、在挑表情。

"""
    if not OWNER_QID:
        raise RuntimeError("没配 owner_qid，不知道以谁的身份说这句")
    rid = os.urandom(8).hex()
    slot: dict = {"ev": threading.Event(), "data": None}
    with DESK_LOCK:
        DESK_PENDING[rid] = slot
    payload = {
        "text": text,
        "qid": OWNER_QID,
        "platform_id": "qq",
        "nickname": "鑫鑫",
        "stream": False,
        "reply_url": f"http://127.0.0.1:{PORT}/api/desk_reply?id={rid}",
    }
    if image_path:
        payload["image_path"] = image_path
    try:
        call_plugin("POST", "chat", payload, plugin=DESK_PLUGIN)
        got = slot["ev"].wait(timeout)
    finally:
        with DESK_LOCK:
            DESK_PENDING.pop(rid, None)
    if not got or not isinstance(slot.get("data"), dict):
        raise RuntimeError("等她的回复超时了")
    return slot["data"]

def _bridge_inject(text: str, image_path: str = "") -> str:
    """只把这句话送进 QQ 私聊会话，不等回包（App 的流式模式用）。

    和 _bridge_chat 的区别：不登记等待槽。她的回复会经 /api/desk_reply 落进
    chat_history.json，手机那边靠 /api/chat/history?since= 轮询拣起来 —— 这样
    一句话的往返不再占着这一个 HTTP 请求，连发几句可以真正并行。

    返回 rid（仅用于日志/排查）。

"""
    if not OWNER_QID:
        raise RuntimeError("没配 owner_qid，不知道以谁的身份说这句")
    rid = os.urandom(8).hex()
    payload = {
        "text": text,
        "qid": OWNER_QID,
        "platform_id": "qq",
        "nickname": "鑫鑫",
        "stream": True,
        "reply_url": f"http://127.0.0.1:{PORT}/api/desk_reply?id={rid}",
    }
    if image_path:
        payload["image_path"] = image_path
    try:
        call_plugin("POST", "chat", payload, plugin=DESK_PLUGIN, timeout=20)
    except (urllib.error.URLError, TimeoutError, OSError) as slow:
        # AstrBot 那边正忙（在跑模型/事件循环被占）：这条多半已经进了队列，
        # 只是没在 20 秒内应声。别让手机因此显示「桥接失败」——她的回复照样
        # 会经 /api/desk_reply 落进聊天记录，手机轮询到就是。
        print(f"[chat] 注入没及时应声，先当已投递：{slow}", flush=True)
    return rid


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


def _chat_append(items_in: list, reply: str, expr: str = "",
                 kind: str = "") -> None:
    """把一问一答写进 App 聊天记录（截图问图也走这里）。

    里就看不到「我截了张图问了一句、她怎么答的」，几次截图之后页面还是空的。

"""
    with CHAT_LOCK:
        hist = _chat_load()
        hist["date"] = _today()
        items = list(hist.get("items") or [])
        for row in items_in:
            if row:
                items.append(row)
        items.append({"role": "assistant", "text": str(reply or ""),
                      "ts": time.time(), "expr": expr,
                      **({"kind": kind} if kind else {})})
        hist["items"] = items[-400:]
        _chat_save(hist)


def _bridge_append(role: str, text: str, ts: float | None = None,
                   source: str = "dshgo", kind: str = "") -> dict:
    """dsh-Go 那边的一问一答写进来。role 只收 user/assistant，text 截 2000 字。
"""
    body = str(text or "").strip()
    if not body:
        return {"status": "error", "message": "text 不能为空"}
    r = str(role or "assistant").strip().lower()
    if r not in ("user", "assistant"):
        r = "assistant"
    row = {"role": r, "text": body[:2000],
           "ts": float(ts) if ts else time.time(),
           "source": str(source or "dshgo")[:20]}
    if kind:
        row["kind"] = str(kind)[:20]
    with BRIDGE_LOCK:
        try:
            with open(BRIDGE_FILE, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")
            _bridge_prune()
        except Exception as exc:  # noqa: BLE001
            return {"status": "error", "message": str(exc)}
    return {"status": "ok", "row": row, "count": _bridge_count()}


def _bridge_prune() -> None:
    """行数超了就重写一遍只留尾部，别让这个文件无限长。
"""
    try:
        if not BRIDGE_FILE.exists():
            return
        if BRIDGE_FILE.stat().st_size < 4 * 1024 * 1024:
            return
        lines = BRIDGE_FILE.read_text(encoding="utf-8").splitlines()
        if len(lines) <= BRIDGE_KEEP:
            return
        tmp = BRIDGE_FILE.with_name(BRIDGE_FILE.name + ".tmp")
        tmp.write_text("\n".join(lines[-BRIDGE_KEEP:]) + "\n", encoding="utf-8")
        os.replace(tmp, BRIDGE_FILE)
    except Exception:  # noqa: BLE001
        pass


def _bridge_rows(limit: int = 40, since: float = 0.0) -> list:
    rows: list = []
    try:
        if not BRIDGE_FILE.exists():
            return []
        for ln in BRIDGE_FILE.read_text(encoding="utf-8").splitlines()[-800:]:
            try:
                r = json.loads(ln)
            except Exception:  # noqa: BLE001
                continue
            if since and float(r.get("ts") or 0) < since:
                continue
            rows.append(r)
    except Exception:  # noqa: BLE001
        return []
    rows.sort(key=lambda r: float(r.get("ts") or 0))
    return rows[-int(limit or 40):]


def _bridge_count() -> int:
    try:
        if not BRIDGE_FILE.exists():
            return 0
        return sum(1 for _ in BRIDGE_FILE.read_text(encoding="utf-8").splitlines())
    except Exception:  # noqa: BLE001
        return 0


def _bridge_recall(query: str = "", limit: int = 10,
                   hours: float = 0.0) -> list:
    """按关键词捞（不分大小写，空格拆词，命中任一算），空 query 就是最近几条。
"""
    since = time.time() - hours * 3600 if hours else 0.0
    rows = _bridge_rows(limit=400, since=since)
    words = [w for w in str(query or "").replace("，", " ").replace(",", " ")
             .split() if w]
    if not words:
        return rows[-int(limit or 10):]
    hit = []
    for r in rows:
        t = str(r.get("text") or "").lower()
        if any(w.lower() in t for w in words):
            hit.append(r)
    return hit[-int(limit or 10):]


def _bridge_note(minutes: float = 60) -> str:
    """她说话时垫一句「手机上那边刚聊过什么」，两边才像同一个人。
"""
    rows = _bridge_rows(limit=3, since=time.time() - minutes * 60)
    if not rows:
        return ""
    parts = []
    for r in rows:
        who = "鑫鑫" if r.get("role") == "user" else "你"
        parts.append(f"{who}：{str(r.get('text') or '')[:120]}")
    return ("（手机上的 dsh-Go 那边，最近这会儿你们聊过："
            + " / ".join(parts)
            + "。这些也是你自己说过的话，别当成别人说的。）")


def _persona_hint() -> str:
    try:
        with open(PLUGIN_CONFIG, "r", encoding="utf-8-sig") as fh:
            cfg = json.load(fh)
        return str((cfg.get("persona") or {}).get("persona_hint") or "").strip()
    except Exception:  # noqa: BLE001
        return ""


def _mem_load(path, key: str) -> list:
    """按 mtime 缓存的 JSON 读取：整份 fact/event 有 700KB 上下，每轮都解析太浪费。
"""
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
    """把三元组拼回一句人话，和 /记忆 指令的输出格式保持一致。
"""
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


# 主导情绪低于这个值就不报具体情绪。六维都落在 0.02 上下时 max 只是「相对最大」，
_MOOD_MIN = 0.05


def _dom_mood(e) -> tuple[str, str, float]:
    """取主导情绪：(维度, 中文词, 数值)。低于 _MOOD_MIN 时中文词返回空串。
"""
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
    """从插件实时状态里取一句情绪 + 最想要的，给模型当现状。取不到就留空。
"""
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


def _install_ipv4_first() -> None:
    """让出站连接优先走 IPv4。

    urllib 会先试它们（黑洞，每条卡 20 秒左右），一次「你好」要 42 秒才回来。
    强行只留 IPv4 后同一次请求 0.6 秒。局域网/本机都是 IPv4，不受影响。

"""
    orig = socket.getaddrinfo
    if getattr(orig, "_shihai_ipv4", False):
        return

    def _v4(host, port, *args, **kw):
        res = orig(host, port, *args, **kw)
        only4 = [x for x in res if x[0] == socket.AF_INET]
        return only4 or res

    _v4._shihai_ipv4 = True      # type: ignore[attr-defined]
    socket.getaddrinfo = _v4


_install_ipv4_first()
_open = urllib.request.urlopen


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
    if not pid and not base:
        # A single enabled provider is unambiguous on the local installation.
        enabled = [p for p in cfg.get("provider", []) if p.get("enable") is True]
        if len(enabled) == 1:
            current = enabled[0]
            for source in cfg.get("provider_sources", []):
                if source.get("id") == current.get("provider_source_id"):
                    keys = source.get("key")
                    key = keys[0] if isinstance(keys, list) and keys else keys
                    return source["api_base"].rstrip("/"), key, current["model"]
    if "/" in pid:
        model = pid.split("/", 1)[1]
    return base, key, model


def _llm_chat(messages: list, timeout: int = 60, max_tokens: int = 700,
              temperature: float = 0.85) -> str:
    base, key, model = _llm_config()
    if not base or not key:
        raise RuntimeError("没找到可用的模型配置")
    body = {"model": model, "messages": messages,
            "temperature": temperature, "max_tokens": max_tokens}
    req = urllib.request.Request(
        base + "/chat/completions",
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": "Bearer " + key},
        method="POST")
    with _open(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", "replace")
    payload = json.loads(raw)
    choices = payload.get("choices") or []
    if not choices:
        raise RuntimeError("模型没返回内容")
    msg = (choices[0] or {}).get("message") or {}
    return str(msg.get("content") or "").strip()


# ==================== 看图：手机截屏问答 ====================
# 只在这里读模型 key，安卓端永远不碰密钥；图片格式先按魔数校验再送云端。
# 提示词只负责"这是谁发给你的什么"，怎么说话交给她自己的人格设定，
# 别写成一份人机对照表（那是读屏软件，不是她）。
# 不是电脑桌面」，免得她把两样东西答混（电脑那张走 desk_look_screen，自带 prompt）。
_VISION_PROMPT = "这是鑫鑫手机上截的整屏，不是电脑桌面。用一两句话说他这会儿在哪个界面、在做什么。"
_IMAGE_KINDS = (
    (b"\xff\xd8\xff", "jpeg"),
    (b"\x89PNG\r\n\x1a\n", "png"),
    (b"GIF87a", "gif"),
    (b"GIF89a", "gif"),
    (b"RIFF", "webp"),
)


def _vision_config() -> tuple[str, str, str]:
    """复用主模型（同一把 key，配置里已声明 image 模态）。

    而 deepseek-v4.1-flash-1017 本身支持图片输入，所以直接走主模型。

"""
    return _llm_config()


def _vision_cloud(blob: bytes, kind: str, prompt: str, timeout: int = 90) -> str:
    base, key, model = _vision_config()
    if not base or not key:
        raise RuntimeError("没找到可用的视觉模型配置")
    data_uri = f"data:image/{kind};base64," + base64.b64encode(blob).decode("ascii")
    body = {
        "model": model,
        "temperature": 0.2,
        "max_tokens": 700,
        "messages": [{
            "role": "user",
            "content": [
                {"type": "text", "text": prompt},
                {"type": "image_url", "image_url": {"url": data_uri}},
            ],
        }],
    }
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
        raise RuntimeError("视觉模型没返回内容")
    content = ((choices[0] or {}).get("message") or {}).get("content") or ""
    if isinstance(content, list):
        content = "".join(str(c.get("text") or "") for c in content if isinstance(c, dict))
    text = str(content).strip()
    if not text:
        raise RuntimeError("视觉模型返回空内容")
    return text


def _ollama_generate(model: str, blob: bytes, prompt: str, options: dict,
                     timeout: int = 150) -> str:
    """本机 Ollama 看图：一次一帧，非流式。
"""
    body = {
        "model": model,
        "prompt": prompt,
        "images": [base64.b64encode(blob).decode("ascii")],
        "stream": False,
        "options": options,
    }
    req = urllib.request.Request(
        "http://127.0.0.1:11434/api/generate",
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST")
    with _open(req, timeout=timeout) as resp:
        payload = json.loads(resp.read().decode("utf-8", "replace"))
    text = str(payload.get("response") or "").strip()
    if not text:
        raise RuntimeError(f"{model} 返回空内容")
    return text


_VISION_LOCAL_MODEL = "qwen2.5vl:3b"
# 一起看（每 7 秒一帧）专用：MiniCPM-V 4.7 1B，本机 Ollama 手动建的模型。
# 1B 的 Q8 约 1GB + mmproj 1.1GB，热态一帧约 6 秒，刚好不拖 7 秒的节奏。
_LIVE_VLM_MODEL = "minicpm-v4.7-1b"


def _shrink_vlm(blob: bytes, max_side: int = 1600) -> bytes:
    """手机整屏截图（1224×2700 这类竖图）直接塞给 3B 会超上下文。

    长边压到 1600 后约 1500 token，字仍认得出。PIL 不可用时原样返回。

"""
    try:
        from PIL import Image
        import io as _io
        im = Image.open(_io.BytesIO(blob))
        w, h = im.size
        side = max(w, h)
        if side <= max_side:
            return blob
        k = max_side / float(side)
        im = im.convert("RGB").resize((max(1, int(w * k)), max(1, int(h * k))), Image.LANCZOS)
        buf = _io.BytesIO()
        im.save(buf, format="JPEG", quality=88)
        return buf.getvalue()
    except Exception:  # noqa: BLE001
        return blob


def _vision_local(blob: bytes, prompt: str, timeout: int = 150) -> str:
    """云端不可用时的兜底：本机 Ollama qwen2.5vl:3b（冷启动可能很慢）。
"""
    blob = _shrink_vlm(blob)
    opts = {"temperature": 0.2, "num_predict": 160, "num_ctx": 8192,
            # 3B 的视觉模型偶尔会陷进复读（Ollama 回 500 prediction aborted,
            # token repeat limit reached）；给点重复惩罚 + 卡死输出长度就能避开。
            "repeat_penalty": 1.3, "repeat_last_n": 256,
            "stop": ["\n\n", "\n用户"]}
    try:
        return _ollama_generate(_VISION_LOCAL_MODEL, blob, prompt, opts, timeout=timeout)
    except Exception as err:  # noqa: BLE001
        # 3B 这条挂了（上下文/OOM/复读）：换一起看那只 1B 再读一次，
        # 读得糙一点也强过弹一句「读图没成」。
        detail = ""
        try:
            detail = (getattr(err, "read", lambda: b"")() or b"").decode("utf-8", "replace")[:300]
        except Exception:  # noqa: BLE001
            detail = ""
        try:
            _lp = BASE / "logs" / "vision_local.log"
            _lp.parent.mkdir(parents=True, exist_ok=True)
            with open(_lp, "a", encoding="utf-8") as _fh:
                _fh.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {err} {detail}\n")
        except Exception:  # noqa: BLE001
            pass
        print(f"[读图] {_VISION_LOCAL_MODEL} 失败：{err} {detail}；改走 {_LIVE_VLM_MODEL}", flush=True)
        return _ollama_generate(_LIVE_VLM_MODEL, blob, prompt,
                                {"temperature": 0.2, "num_predict": 160, "num_ctx": 4096},
                                timeout=timeout)


def _vision_live(blob: bytes, prompt: str, timeout: int = 60) -> str:
    """一起看这一帧交给 MiniCPM-V 4.7 1B 看（本机 GPU，图不出门）。
"""
    return _ollama_generate(
        _LIVE_VLM_MODEL, blob, prompt,
        # 4096 上下文正好装一帧手机屏；输出掐到 90 token，一句话就够。
        {"temperature": 0.2, "num_predict": 90, "num_ctx": 4096,
         "repeat_penalty": 1.1},
        timeout=timeout)


# 「一起看」（live=true）用的提示词：MiniCPM-V 1B 容易照单念图标，
# 所以明说「别念图标、别猜看不到的」，只要一句「在哪个界面、在做什么」。
_LIVE_PROMPT = ("这是一张手机整屏截图。用一两句中文说清：这会儿在哪个界面、在做什么、"
                "有没有值得注意的事。别逐个念图标和 App 名，别猜图上看不到的东西，"
                "30 字以内，不要提问、不要建议。")
_LIVE_LAST = {"text": ""}
# 最后一次「一起看」真看到画面的时间：聊天时用它判断现在是不是正在陪看。
_LIVE_SEEN = {"ts": 0.0}


def _live_same(text: str) -> bool:
    """这一帧跟上一帧说的几乎一样就别再冒一条。

    一起刷抖音时画面几秒才换一次，不去重就是每 7 秒给她复读一遍同样的描述，
    手机列表会被"看着"刷满。
"""
    import difflib
    prev = str(_LIVE_LAST.get("text") or "")
    _LIVE_LAST["text"] = text
    if not prev:
        return False
    return difflib.SequenceMatcher(None, prev, text).ratio() > 0.86


# ── 「一起看」的场景段：压上下文的地方 ────────────────────────────────
# 7 秒一帧，一小时五百多帧；要是每帧都当成"看过的一句话"存下来，
# 上下文迟早被这些旁白灌满，而且九成是同一画面上重复描述。
# 所以服务端先把帧并成"段"：画面没变就只延长这一段，变了才开新段。
# 内存里只留最近 15 分钟，更早的收尾落盘（一句话 + 起止时间，不留图不留帧）。
_LIVE_SEG_SAME = 0.86        # 与当前段描述相似度高于此值 → 同一画面
_LIVE_SEG_GAP = 150          # 距上帧超过 150 秒，就算换场景，另起一段
_LIVE_SEG_KEEP = 900         # 内存窗口 15 分钟
_LIVE_SEG_MAX = 60           # 段数上限
_LIVE_SEGMENTS: list = []
_LIVE_SEG_SEQ = {"id": 0}
_LIVE_LOG = BASE / "live_scene_log.jsonl"


def _live_log_append(seg: dict) -> None:
    """一段收尾时落一行归档：只有一句话和起止时间，不存图、不存帧。
"""
    if seg.get("logged"):
        return
    seg["logged"] = True
    try:
        row = {"from": round(float(seg["start"]), 1),
               "to": round(float(seg["end"]), 1),
               "text": str(seg.get("text") or ""),
               "frames": int(seg.get("frames") or 0)}
        with open(_LIVE_LOG, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    except Exception:  # noqa: BLE001
        pass


def _live_observe(text: str) -> dict:
    """把一帧描述并进场景段，返回这段是不是新开的。
"""
    import difflib
    now = time.time()
    _LIVE_SEEN["ts"] = now
    segs = _LIVE_SEGMENTS
    seg = None
    if segs:
        last = segs[-1]
        ratio = difflib.SequenceMatcher(None, str(last["text"]), text).ratio()
        if ratio > _LIVE_SEG_SAME and (now - float(last["end"])) <= _LIVE_SEG_GAP:
            seg = last
    is_new = seg is None
    if seg is None:
        if segs:
            _live_log_append(segs[-1])              # 上一段收尾归档
        _LIVE_SEG_SEQ["id"] += 1
        seg = {"id": _LIVE_SEG_SEQ["id"], "start": now, "end": now,
               "text": text, "frames": 0, "logged": False}
        segs.append(seg)
        while len(segs) > _LIVE_SEG_MAX:
            _live_log_append(segs.pop(0))
    seg["end"] = now
    seg["frames"] = int(seg.get("frames") or 0) + 1
    # 滑出内存窗口的段：先归档再丢
    while segs and float(segs[0]["end"]) < now - _LIVE_SEG_KEEP:
        _live_log_append(segs.pop(0))
    return {"new": is_new, "id": int(seg["id"]),
            "frames": int(seg["frames"]),
            "span": int(now - float(seg["start"]))}


def _live_rows(since: float, limit: int = 40) -> list:
    """窗口内的段：内存里的最近段 + 归档里更早的部分，去重后按时间排。
"""
    rows = []
    try:
        if _LIVE_LOG.exists():
            for ln in _LIVE_LOG.read_text(encoding="utf-8").splitlines()[-800:]:
                try:
                    r = json.loads(ln)
                except Exception:  # noqa: BLE001
                    continue
                if float(r.get("to") or 0) >= since:
                    rows.append(r)
    except Exception:  # noqa: BLE001
        pass
    for seg in _LIVE_SEGMENTS:
        rows.append({"from": seg["start"], "to": seg["end"],
                     "text": seg["text"], "frames": seg["frames"]})
    seen, out = set(), []
    for r in sorted(rows, key=lambda x: float(x.get("from") or 0)):
        key = (round(float(r.get("from") or 0), 0), str(r.get("text") or ""))
        if key in seen:
            continue
        seen.add(key)
        out.append(r)
    return out[-limit:]


def _live_recap(minutes: float) -> dict:
    """给她"刚才看了什么"的一句话回顾——只取段，不取帧。

    这是唯一会进上下文的东西：峰值两百来字，用完即弃，
    不写聊天记录、不进长期记忆。

"""
    now = time.time()
    rows = _live_rows(now - minutes * 60)
    parts = []
    for r in rows:
        a = time.strftime("%H:%M", time.localtime(float(r["from"] or 0)))
        b = time.strftime("%H:%M", time.localtime(float(r["to"] or 0)))
        span = a if a == b else f"{a}–{b}"
        parts.append(f"{span} {str(r['text']).strip()}")
    text = "；".join(parts)
    clipped = len(text) > 200
    if clipped:                      # 太长就从最早的一段开始丢，留最近的
        while parts and len("；".join(parts)) > 200:
            parts.pop(0)
        text = "……；" + "；".join(parts)
    return {"status": "ok", "window_minutes": minutes,
            "count": len(rows), "clipped": clipped,
            "segments": [{"from": round(float(r["from"] or 0), 1),
                          "to": round(float(r["to"] or 0), 1),
                          "text": str(r["text"] or ""),
                          "frames": int(r.get("frames") or 0)} for r in rows],
            "text": text}


def _live_note(minutes: float = 8) -> str:
    """正在陪看时给聊天加一句「现场」：她要知道现在的画面，才不会拿旧图当现在。

    里看过的插图（蓝头发女仆装那张）——因为聊天走的是 QQ 那条会话，看不到 live
    这条链路的画面段。这里把最近 8 分钟看到的段落垫在她这句前面。
    超过 2 分钟没再看到帧就当没在陪看，不加。

"""
    now = time.time()
    if now - float(_LIVE_SEEN["ts"]) > 120:
        return ""
    try:
        text = str(_live_recap(minutes).get("text") or "").strip()
    except Exception:  # noqa: BLE001
        return ""
    if not text:
        return ""
    return ("（现场：你现在正陪鑫鑫一起看他的手机屏幕，最近这几分钟看到的是："
            + text
            + "。他问「你看了些啥 / 刚才那个」就照这里的画面答，"
              "别拿以前 QQ 里看过的图片或表情包当现在。"
              "你现在确实看得到他的手机，别说「我只能看电脑 / 手机我看不见」。）")


def _chat_with_live(text: str, extra: str = "") -> str:
    """聊天文本前垫一句现场（只在陪看时垫），需要时末尾再跟上「安静/可以说了」的说明。
"""
    note = _live_note()
    bridge = _bridge_note(60)
    parts = [p for p in (note, bridge, str(text or ""), extra) if p]
    return "\n".join(parts)


# ── 他这会儿在哪儿说话：手机聊天页 / 悬浮球 / QQ ─────────────────────
# 手机聊天页和悬浮球最后都落到 /api/chat，再经桥注入 QQ 那条会话，
# 隔了半小时以上才动手机，就把「从 QQ 那边转过来」讲出来，免得她以为
# 还在同一个对话框里，也免得她把"刚才"说串。
_VENUE_FILE = DATA_ROOT / "plugin_data" / "shihai" / "last_venue.json"
_VENUE_GAP = 1800          # 半小时内算同一场，超过就算换了地方


def _venue_note(venue: str = "phone") -> str:
    now = time.time()
    prev: dict = {}
    try:
        if _VENUE_FILE.exists():
            prev = json.loads(_VENUE_FILE.read_text(encoding="utf-8")) or {}
    except Exception:  # noqa: BLE001
        prev = {}
    last = str(prev.get("venue") or "")
    last_at = float(prev.get("at") or 0) or 0.0
    gap = (now - last_at) if last_at else 1e12
    try:
        _VENUE_FILE.parent.mkdir(parents=True, exist_ok=True)
        _VENUE_FILE.write_text(
            json.dumps({"venue": venue, "at": now}, ensure_ascii=False), encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass
    if venue == "phone":
        if last == "phone" and gap < _VENUE_GAP:
            return "（他这会儿在手机上跟我说话。）"
        if gap < _VENUE_GAP:
            return "（他刚从 QQ 那个窗口换到识海 App 里接着说——两个都在手机上，只是地方换了。）"
        return ("（隔了一阵，他这会儿是在识海 App 里找我，不是 QQ 对话框；"
                "两边都算手机，别当成他换了台设备。）")
    return ""


# ── 她自己挑时机说一句 ────────────────────────────────────────────
# 旁白是"画面说明书"，机制是"画面一变就说"，听久了像播报。
# 这里换成她的判断：每段最多试一次，她自己决定这句要不要说。
# 说就冒她的正常气泡；不说就保持安静——陪看本来大部分时间是安静的。
_LIVE_SPOKE_GAP = 12          # 新画面之间至少隔 12 秒再换一句，免得两帧连着抢话
_LIVE_SILENT_FORCE = 60       # 画面一直没大变也不能一直哑着：隔一分钟给一次开口机会
_LIVE_LAST_SPOKE = {"ts": 0.0}

# 插话用的人设：只取「她是谁 + 说话方式」这一小段。
# 等她一句等到画面都换了。短版本照样是她的口气。
ROLE_NAME = str(_scfg.get("role_name", "小满")).strip() or "小满"
_LIVE_PERSONA = (f"你是{ROLE_NAME}，鑫鑫身边那条鲸鱼娘，蓝白配色、穿女仆装。说话短、口语、"
                 "带点黏人和调皮的劲儿，偶尔自嘲。不说客套话，不提自己是模型。")


def _live_her_line(desc: str):
    """返回她要说的那句；她选"不说"返回 ""；模型没调通返回 None（退旁白）。
"""
    if not PERSONA_BASE and not _LIVE_PERSONA:
        return None
    sys_msg = (_LIVE_PERSONA + "\n\n"
               "你正陪着鑫鑫看他的手机屏幕，但你看不到图，只拿到一句文字描述。\n"
               "规则：每看到一个**新画面**，就说一句你自己的想法或反应——"
               "觉得好笑就笑、他在认真做难事就小声夸、画面不对劲就嘀咕一句；"
               "20 字以内，用你自己的口气，像旁边坐着的人随口说的那句。\n"
               "不要复述画面里有什么（他已经看见了），不提问、不建议、不解释。\n"
               "只有一种情况别说：太私密（密码、支付、聊天记录），只回两个字：不说。")
    msgs = [{"role": "system", "content": sys_msg},
            {"role": "user", "content": "画面：" + str(desc or "")}]
    try:
        # 插话要快：15 秒内给不出来就交给旁白兜底，别让一句迟到两分钟。
        # max_tokens 给足 160：这个模型会先吐一段思考，给 60 的话思考就吃光了、
        # content 空着回来，等于她一直「不说」。
        out = _llm_chat(msgs, timeout=15, max_tokens=160)
    except Exception as exc:  # noqa: BLE001
        print(f"[live] 她这句没生成出来：{exc}")
        return None
    out = re.sub(r"<[^>]+>", "", str(out or "")).strip().strip('"“”')
    if not out or out.startswith("不说"):
        return ""
    return _brief_reply(out, 40)


# ── 看完一段视频，说下想法 ────────────────────────────────────────
# 再针对「整个过程」说一句她的想法 —— 比逐帧解说像人。
_LIVE_RUN = {"frames": [], "start": 0.0, "last": 0.0, "quiet": 0}
_LIVE_RUN_MAX = 14           # 一段最多记 14 帧（约 100 秒）
_LIVE_RUN_MIN = 4            # 少于 4 帧就当只是划了两下，不值得点评
_LIVE_RUN_FORCE = 150        # 画面一直在变（打游戏）时，满 2.5 分钟也收一段、说一句
_LIVE_THOUGHT_GAP = 120      # 两段的点评之间至少隔 2 分钟
_LIVE_THOUGHT_LAST = {"ts": 0.0}


def _live_run_summary(frames: list) -> str:
    """挑几帧按时间顺序拼一句：开头、三分之一、三分之二、结尾。
"""
    if len(frames) <= 5:
        return "；".join(frames)
    idx = (0, len(frames) // 3, 2 * len(frames) // 3, len(frames) - 1)
    return "；".join(frames[i] for i in idx)


def _live_run_push(text: str):
    """记一帧画面；「一段视频」刚看完时返回要点摘要（否则 None）。
"""
    import difflib
    now = time.time()
    run = _LIVE_RUN
    frames = run["frames"]
    if not frames:
        run.update({"frames": [text], "start": now, "last": now, "quiet": 0})
        return None
    if now - float(run["last"]) > 20:
        # 中间断了好几帧（切走 / 息屏），上一段不算了，重新起
        run.update({"frames": [text], "start": now, "last": now, "quiet": 0})
        return None
    quiet = difflib.SequenceMatcher(None, frames[-1], text).ratio() > 0.86
    if quiet:
        # 连续两帧画面没变，才算这段视频停了（只看一帧容易在视频中段误判）
        run["quiet"] = int(run.get("quiet") or 0) + 1
        run["last"] = now
        if (int(run["quiet"]) >= 2 and len(frames) >= _LIVE_RUN_MIN
                and now - float(run["start"]) >= 20):
            out = _live_run_summary(frames)
            run.update({"frames": [], "start": 0.0, "last": 0.0, "quiet": 0})
            return out
        return None
    run["quiet"] = 0
    frames.append(text)
    run["last"] = now
    if len(frames) > _LIVE_RUN_MAX:
        del frames[:-_LIVE_RUN_MAX]

    # 从这段里挑几句给他一句陪玩式的话，然后重新起一段接着看。
    if (now - float(run["start"]) >= _LIVE_RUN_FORCE
            and len(frames) >= _LIVE_RUN_MIN):
        out = _live_run_summary(frames)
        run.update({"frames": [text], "start": now, "last": now, "quiet": 0})
        return out
    return None


# ── 「先安静一下」 ────────────────────────────────────────────────
# 默认静默 10 分钟；说「可以说话了」立刻恢复。只在他最近在陪看时认这几句话，
# 免得平时闲聊里蹦出个「安静」也被当成指令。
_LIVE_MUTE = {"until": 0.0, "seconds": 600}
_MUTE_HINTS = ("安静一下", "安静一会儿", "安静一会", "安静点", "先安静", "别说话",
               "先别说", "别插话", "先别吵", "静默一下", "安静会儿")
_RESUME_HINTS = ("可以说话了", "可以说话", "可以说啦", "不用安静了", "别安静了",
                 "继续说", "你说吧", "出声吧", "接着看")


def _live_muted() -> bool:
    return time.time() < float(_LIVE_MUTE["until"])


def _live_mute_apply(text: str) -> str:
    """他这句话是不是在下「安静 / 可以说了」的指令；是就记下来并返回给她的一句说明。
"""
    if time.time() - float(_LIVE_SEEN["ts"]) > 300:
        return ""            # 五分钟没一起看，就当他只是随口说的
    body = str(text or "")
    for w in _RESUME_HINTS:
        if w in body:
            if _live_muted():
                _LIVE_MUTE["until"] = 0.0
                return ("（鑫鑫说可以出声了：一起看的时候你接着小声说，"
                        "回一句「好，我回来啦」就行。）")
            return ""
    for w in _MUTE_HINTS:
        if w in body:
            secs = int(_LIVE_MUTE["seconds"])
            _LIVE_MUTE["until"] = time.time() + secs
            return (f"（鑫鑫让你先安静 {secs // 60} 分钟：这段一起看你不出声，"
                    "回一句答应就行，别多说。）")
    return ""


_LIVE_ASK_PAT = re.compile(
    r"(看了(些)?(什|啥)么|看了些啥|你看到|看到什么|看到啥|在看什么|在干嘛|"
    r"刚才.{0,8}(什么|啥|哪个)|这个视频|那段视频|这视频|当前画面|"

    # 这句话被当普通闲聊丢给 QQ 会话，她照着人设回「我这边只看得到电脑，手机上的看不见」，
    # 明明一起看开着。把这类短问法补进来。
    r"看了(吗|没|么)|你看了|看到(了)?(吗|没)|看见(了)?(吗|没)|"
    r"看得见|看得到|能看到|能看见|"
    r"(手机|屏幕|画面|抖音|视频).{0,8}(看看|看一眼|瞧|瞄))"
)


def _live_answer(question: str):
    """他问「你看了些什么」时就地用画面段回答，别让她去翻 QQ 里的旧图。

    蓝头发女仆装插图 —— 聊天那条会话一提到「看了」，第一反应就是那张图。
    这类问题干脆不送进 QQ，直接拿最近 24 分钟的画面段，让她用自己的口气答。

"""
    if not _LIVE_ASK_PAT.search(str(question or "")):
        return ""
    q = str(question or "")
    # 「你看了我昨天发的消息吗」这种也带「看了」，但问的不是眼前这块屏 ——
    # 提到消息/文件/昨天又没有屏幕词，就交回普通聊天，别抢答画面。
    if re.search(r"(消息|文件|链接|邮件|图片|照片|昨天|前天|上次|上回|发的)", q) \
            and not re.search(r"(屏幕|画面|手机|抖音|视频|刚才|现在)", q):
        return ""
    fresh = time.time() - float(_LIVE_SEEN["ts"]) <= 300
    if not fresh and float(_LIVE_SEEN["ts"]) > 0:
        # 一起看刚才还开着、现在画面断了：别让她回「我看不到你的手机」，
        # 他是要她看一眼，听见「看不见」只会以为整条链路坏了。
        return _brief_reply(
            "这会儿你的屏幕没送到我这儿，画面断了。你把「一起看」重新点一下，"
            "等我这边又看到帧了再问我，我就说得出来刚才在看什么。", 90)
    if not fresh:
        return ""
    try:
        recap = _live_recap(24)
    except Exception:  # noqa: BLE001
        return ""
    seen = str(recap.get("text") or "").strip()
    if not seen:
        # 刚开一起看、段还没攒出来：拿最后一帧的描述顶上，总比一句「看不到」强
        seen = str(_LIVE_LAST.get("text") or "").strip()
    if not seen:
        return ""
    sys_msg = (_LIVE_PERSONA + "\n\n"
               "他问的，是你俩刚一起看的手机屏幕。下面是你看到的画面（按时间）。\n"
               "用一两句口语答他看到了什么，可以带一点你的反应；25 字以上、60 字以内。\n"
               "只用下面这些画面说话。绝不要提头像、插图、表情包、别处发过的图 —— "
               "他问的是刚才这块屏幕。也别说「我看不到手机/只能看电脑」，你现在就是在看。")
    msgs = [{"role": "system", "content": sys_msg},
            {"role": "user", "content": f"他问：{question}\n看到的画面：{seen}"}]
    try:
        out = _llm_chat(msgs, timeout=25, max_tokens=400)
    except Exception as exc:  # noqa: BLE001
        print(f"[live] 「看了什么」没答出来：{exc}")
        return ""
    out = re.sub(r"<[^>]+>", "", str(out or "")).strip().strip('"“”')
    return _brief_reply(out, 90) if out else ""


def _live_thought(summary: str):
    """看完一段视频后她的一句想法；觉得没什么可说的返回 ""，模型没通返回 None。
"""
    if not _LIVE_PERSONA:
        return None
    sys_msg = (_LIVE_PERSONA + "\n\n"
               "鑫鑫刚陪你一起看完一小段手机视频，下面是你看到的几帧（按时间顺序）。\n"
               "用一两句口语说说你的想法或反应：可以吐槽、感慨、替他总结一句，"
               "像旁边坐着的人看完才开口。\n"
               "不要复述画面里有什么，不提问、不建议、不解释。25 字以内。\n"
               "如果这些只是几页界面操作、没什么内容可言，就只回两个字：不说。")
    msgs = [{"role": "system", "content": sys_msg},
            {"role": "user", "content": "这段看到的：" + str(summary or "")}]
    try:
        # 这个模型先吐一段思考，给太少会被思考吃光、正文空着回来（400 比 200 稳）
        out = _llm_chat(msgs, timeout=25, max_tokens=400)
    except Exception as exc:  # noqa: BLE001
        print(f"[live] 看完的点评没生成出来：{exc}")
        return None
    out = re.sub(r"<[^>]+>", "", str(out or "")).strip().strip('"“”')
    if not out or out.startswith("不说"):
        return ""
    return _brief_reply(out, 40)


# 手机看图卡片只放两三句：满屏 App 的图很容易被念成流水账，
# 这里在句号处硬截一刀，宁可少说一句，也不把整屏文字搬下来。
_VISION_CARD_CHARS = 100


def _brief_reply(text: str, limit: int = _VISION_CARD_CHARS) -> str:
    """把看图回复压到 limit 字内，尽量断在句末；没句号就截断加省略号。
"""
    s = re.sub(r"\s+", " ", str(text or "")).strip()
    if len(s) <= limit:
        return s
    window = s[: limit + 1]
    cut = -1
    for mark in ("。", "！", "？", "；"):
        idx = window.rfind(mark)
        if idx > cut:
            cut = idx
    if cut >= 40:                       # 至少留两句的量，别截成半句话
        return window[: cut + 1]
    return s[:limit].rstrip() + "…"


def _vision_api(self):
    """POST /api/vision —— {image|image_base64, prompt}，回文字描述。
"""
    body = self._read_body() or {}
    q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
    direct = (q.get("direct", [""])[0] or "").strip().lower() in ("1", "true", "yes")
    raw = str(body.get("image") or body.get("image_base64") or "").strip()
    if not raw:
        self._send(400, {"status": "error", "message": "没收到截图"})
        return
    if raw.startswith("data:"):
        head, _, raw = raw.partition(",")
        if ";base64" not in head:
            self._send(400, {"status": "error", "message": "只接受 base64 图片"})
            return
    try:
        blob = base64.b64decode(raw, validate=True)
    except Exception:  # noqa: BLE001
        self._send(400, {"status": "error", "message": "截图 base64 解析失败"})
        return
    if len(blob) < 64:
        self._send(400, {"status": "error", "message": "截图太小，可能截屏失败"})
        return
    if len(blob) > 12 * 1024 * 1024:
        self._send(400, {"status": "error", "message": "截图超过 12MB，请压缩后再传"})
        return
    kind = ""
    for magic, name in _IMAGE_KINDS:
        if blob.startswith(magic):
            kind = name
            break
    if kind == "webp" and len(blob) >= 12 and blob[8:12] != b"WEBP":
        kind = ""
    if not kind:
        self._send(400, {"status": "error",
                         "message": "只支持 png / jpeg / webp / gif 图片"})
        return
    prompt_raw = str(body.get("prompt") or "").strip()[:500]
    prompt = prompt_raw or _VISION_PROMPT
    model = "qwen-vl-plus"
    # 「一起看」：只读不答。必须绕开桥——注入 QQ 就会让她回一条，每 7 秒回一条
    # 等于刷屏；也不落聊天记录、不换表情，纯旁白。
    if bool(body.get("live")):
        live_prompt = prompt_raw or _LIVE_PROMPT
        model = _LIVE_VLM_MODEL
        # 一起看这一帧：MiniCPM-V 4.7 1B（本机 GPU）先看；它没起来才退到
        # 老读图模型 qwen2.5vl:3b；云只在显式 allow_cloud=1 时兜底。
        try:
            text = _vision_live(blob, live_prompt, timeout=60)
        except Exception as vlm_err:  # noqa: BLE001
            print(f"[live] MiniCPM-V 没看成，退读图模型：{vlm_err}")
            try:
                text = _vision_local(blob, live_prompt, timeout=45)
                model = _VISION_LOCAL_MODEL
            except Exception as local_err:  # noqa: BLE001
                if bool(body.get("allow_cloud")):
                    text = _vision_cloud(blob, kind, live_prompt, timeout=45)
                    model = "qwen-vl-plus"
                else:
                    print(f"[live] 本地读图都没成，这帧跳过：{local_err}")
                    self._send(200, {"status": "ok", "reply": "", "live": True,
                                     "same": True, "seg_new": False, "seg": 0,
                                     "model": "local-fail"})
                    return
        text = re.sub(r"\s+", " ", str(text or "")).strip()
        if not text:
            self._send(200, {"status": "ok", "reply": "", "live": True,
                             "same": True, "seg_new": False, "seg": 0,
                             "model": model})
            return
        seg = _live_observe(text)

        # 先把这帧记进「这一段视频」，等画面停下来（连续两帧同屏）再一次性点评；
        # 光是划两下、翻两页的，不算视频，不点评。
        thought = ""
        summary = ""
        if not _live_muted():
            summary = _live_run_push(text)
        if summary and (time.time() - float(_LIVE_THOUGHT_LAST["ts"])) >= _LIVE_THOUGHT_GAP:
            th = _live_thought(summary)
            if isinstance(th, str) and th.strip():
                thought = th.strip()
                _LIVE_THOUGHT_LAST["ts"] = time.time()
                _LIVE_LAST_SPOKE["ts"] = time.time()
        # 时机由她自己判断：新画面 + 距上次开口满 45 秒才问她一次"这句要不要说"。
        # 她说 → 冒她的气泡（who=her）；她说"不说" → 这一帧就安静过去。
        say, who, line, her_model = False, "live", text, model
        if _live_muted():
            # 他刚说了「先安静一下」：这一帧照样看、照样记，但一个字都不往外说
            say, who = False, "live"
        elif thought:
            say, who, line, her_model = True, "her", thought, "她·看完"
        elif seg["new"] and (time.time() - float(_LIVE_LAST_SPOKE["ts"])) >= _LIVE_SPOKE_GAP:
            her = _live_her_line(text)
            _LIVE_LAST_SPOKE["ts"] = time.time()
            if isinstance(her, str) and her.strip():
                say, who, line = True, "her", her.strip()
                her_model = "她"
            elif her is None:
                # 她这条没生成出来（模型没通）：退回机器旁白，至少让人看见"她在看"
                say, who, line = True, "live", text
        elif (time.time() - float(_LIVE_LAST_SPOKE["ts"])) >= _LIVE_SILENT_FORCE:
            # 一直在同一个视频/同一页里，画面没跨过 0.86 的「换画面」线，按段算她永远
            # 不开口——他看到的就成了「一起看这个功能她不说话」。隔一分钟还是给她
            # 一次说话的机会：看的还是这段，但已经能说一句了。
            her = _live_her_line(text)
            _LIVE_LAST_SPOKE["ts"] = time.time()
            if isinstance(her, str) and her.strip():
                say, who, line = True, "her", her.strip()
                her_model = "她"
            elif her is None:
                say, who, line = True, "live", text
        self._send(200, {"status": "ok", "reply": line, "live": True,
                         "say": say, "who": who,
                         "same": not seg["new"], "seg_new": seg["new"],
                         "seg": seg["id"], "seg_frames": seg["frames"],
                         "seg_span": seg["span"], "model": her_model})
        return

    # 也不再让模型二次加工她的口气——读到什么就回什么。

    if VISION_LOCAL_ONLY:
        try:
            reply = _vision_local(blob, prompt, timeout=60)
        except Exception as local_err:  # noqa: BLE001
            self._send(200, {"status": "error",
                             "message": f"本机读图没成（{local_err}）。看看 Ollama 还开着没。"})
            return
        expr = _pick_expression(reply, _last_expr())
        card = reply if direct else _brief_reply(reply)
        _chat_append(
            [{"role": "user", "text": "［截图］",
              "ts": time.time(), "kind": "vision"}],
            card, expr, kind="vision")
        self._send(200, {"status": "ok", "reply": card, "model": _VISION_LOCAL_MODEL,
                         "expr": expr, "via": "local"})
        return
    # 看图也交给她本人：截图存本机临时文件，连同问题一起注入 QQ 私聊，
    # 回复和表情（mood）都从她这一次的回答里来，跟电脑桌宠同一个来源。
    # direct=1 时绕开桥（她正在工具调用里看屏幕，再注入会绕回自己）。
    if CHAT_VIA_QQ and not direct:
        tmp_fp = None
        try:
            tmp_dir = BASE / "_vision_uploads"
            tmp_dir.mkdir(parents=True, exist_ok=True)
            tmp_fp = tmp_dir / f"vision_{os.urandom(4).hex()}.{kind}"
            tmp_fp.write_bytes(blob)
            out = _bridge_chat(prompt, image_path=str(tmp_fp))
            reply = str(out.get("text") or "").strip()
            if reply:
                card = reply if direct else _brief_reply(reply)
                expr = _expr_of(out.get("mood"), reply, _last_expr())
                # 截图问答也落进 App 聊天记录，聊天页里才看得见"我截了什么、她答了什么"
                _chat_append(
                    [{"role": "user", "text": "［截图］",
                      "ts": time.time(), "via": "qq", "kind": "vision"}],
                    card, expr, kind="vision")
                self._send(200, {"status": "ok", "reply": card, "model": "她",
                                 "expr": expr, "via": "qq"})
                return
        except Exception as bridge_err:  # noqa: BLE001
            print(f"[vision] 桥没走通，回退本地看图：{bridge_err}")
        finally:
            if tmp_fp is not None:
                try:
                    tmp_fp.unlink(missing_ok=True)
                except OSError:
                    pass
    try:
        reply = _vision_cloud(blob, kind, prompt)
    except Exception as cloud_err:  # noqa: BLE001
        try:
            reply = _vision_local(blob, prompt)
            model = "qwen2.5vl:3b"
        except Exception as local_err:  # noqa: BLE001
            self._send(200, {"status": "error",
                             "message": f"云端看图失败：{cloud_err}；本地兜底也失败：{local_err}"})
            return
    expr = _pick_expression(reply, _last_expr())
    card = reply if direct else _brief_reply(reply)
    _chat_append(
        [{"role": "user", "text": "［截图］",
          "ts": time.time(), "kind": "vision"}],
        card, expr, kind="vision")
    self._send(200, {"status": "ok", "reply": card,
                     "model": model, "expr": expr})


# ---------- 表情清单：由模型自己挑，不合法就回落到默认 ----------
EXPRESSIONS_FILE = BASE / "expressions" / "manifest.json"
_EXPR_CACHE = {"mtime": -1.0, "data": {}}
_EXPR_TAG_RE = re.compile(r"\[\[\s*expr\s*[:：]\s*([a-zA-Z0-9_]+)\s*\]\]")


def _expression_data() -> dict:
    try:
        mtime = EXPRESSIONS_FILE.stat().st_mtime
    except OSError:
        return {}
    if _EXPR_CACHE["data"] and _EXPR_CACHE["mtime"] == mtime:
        return _EXPR_CACHE["data"]
    try:
        with open(EXPRESSIONS_FILE, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    _EXPR_CACHE["mtime"] = mtime
    _EXPR_CACHE["data"] = data
    return data


def _expression_items() -> list:
    items = _expression_data().get("expressions") or []
    return [e for e in items if isinstance(e, dict) and e.get("id")]


def _expression_ids() -> set:
    return {str(e.get("id")) for e in _expression_items()}


def _default_expression() -> str:
    ids = _expression_ids()
    wanted = str(_expression_data().get("default") or "calm")
    if wanted in ids:
        return wanted
    return "calm" if "calm" in ids else (sorted(ids)[0] if ids else "calm")


def _expression_catalog() -> str:
    rows = []
    for e in _expression_items():
        use = "、".join(str(x) for x in (e.get("use_when") or [])[:4])
        rows.append(f"- {e.get('id')}｜{e.get('name') or ''}｜"
                    f"{e.get('emotion') or ''}｜适合：{use}")
    return "\n".join(rows)


def _expression_prompt(prev: str = "") -> str:
    catalog = _expression_catalog()
    if not catalog:
        return ""
    keep = ""
    if prev:
        keep = (f"\n你上一轮挂着的脸是 {prev}。情绪有惯性：这条要是跟上一轮没明显变化，"
                f"就照抄 {prev}，别一句换一张脸。")
    return (
        "表情标记（内部规则，绝对不要把这段解释给鑫鑫）：\n"
        + catalog
        + "\n回复正文写完后，在最后追加 [[expr:id]]，只能填上面某一个 id，"
          "按你这条回复的情绪挑最贴近的那个；calm 只留给真的没什么起伏的话，别图省事。"
          "带问号不等于疑惑，轻微抱怨不等于生气。"
          "标记不要出现在正文中间，也不要解释它。"
        + keep
    )


def _split_expression(text: str) -> tuple[str, str]:
    """把模型回复里的 [[expr:id]] 摘掉，返回 (正文, 合法表情 id)。
"""
    raw = str(text or "")
    ids = _expression_ids()
    default = _default_expression()
    found = _EXPR_TAG_RE.findall(raw)
    cleaned = _EXPR_TAG_RE.sub("", raw).strip()
    expr = found[-1].lower() if found else ""
    if expr not in ids:
        expr = default
    return cleaned, expr


def _pick_expression(text: str, prev: str = "") -> str:
    """看图 / 兜底链路：让文本模型选一个表情，失败/选不出就回默认。

    prev 是她上一张脸：情绪有惯性，没明显转向就输出 same，别一句一换。
"""
    default = _default_expression()
    catalog = _expression_catalog()
    if not catalog:
        return default
    try:
        head = ""
        if prev:
            head = (f"她现在挂着的脸是 {prev}。除非这句话明显偏到别的情绪，"
                    "否则输出 same（保持不动）。\n")
        out = _llm_chat(
            [
                {"role": "system",
                 "content": ("你只负责选表情，只输出一个表情 id（或 same），不要标点，不要解释。\n"
                             "默认 calm：普通回答、日常闲聊、没什么情绪的话，一律 calm 或 same。\n"
                             "只有整句本身明显在闹情绪——撒娇生气(sulk)、真的很开心(happy)、"
                             "难过(sad)、被夸到(love 或 proud)、特别兴奋(excited)——才换。\n"
                             "不许因为句子里出现一两个情绪字就换脸。")},
                {"role": "user",
                 "content": f"可选表情：\n{catalog}\n\n{head}这句话该配哪个表情 id？\n{text[:600]}"},
            ],
            timeout=30, max_tokens=200, temperature=0.1,
        )
    except Exception:  # noqa: BLE001
        return default
    ids = _expression_ids()
    text = str(out or "").lower()
    if re.search(r"(?<![a-z])same(?![a-z])", text):
        return prev or default
    tag = _EXPR_TAG_RE.findall(text)
    if tag and tag[-1] in ids:
        return tag[-1]
    # 长的 id 先匹配，避免 content2 被 content 截胡
    for eid in sorted(ids, key=len, reverse=True):
        if re.search(rf"(?<![a-z0-9_]){re.escape(eid)}(?![a-z0-9_])", text):
            return eid
    return default


def _last_expr() -> str:
    """聊天记录里最后一张她挂着的脸，给情绪惯性当先验用。
"""
    try:
        hist = _chat_load()
        for m in reversed(hist.get("items") or []):
            e = str(m.get("expr") or "").strip().lower()
            if e and e in _expression_ids():
                return e
    except Exception:  # noqa: BLE001
        pass
    return ""


def _expr_now_file() -> "pathlib.Path":
    import pathlib
    return BASE / "_expr_now.json"


def _expr_now_read() -> dict:
    """桌宠手动换的那张脸（谁换的、什么时候）。没有文件就是空的。
"""
    try:
        import json as _j
        d = _j.loads(_expr_now_file().read_text(encoding="utf-8"))
        if isinstance(d, dict):
            e = str(d.get("expr") or "").strip().lower()
            return {"expr": e, "ts": float(d.get("ts") or 0.0)}
    except Exception:  # noqa: BLE001
        pass
    return {"expr": "", "ts": 0.0}


def _expr_now_write(expr: str) -> dict:
    try:
        import json as _j
        rec = {"expr": expr, "ts": time.time()}
        _expr_now_file().write_text(_j.dumps(rec, ensure_ascii=False), encoding="utf-8")
        return rec
    except Exception:  # noqa: BLE001
        return {"expr": expr, "ts": time.time()}


def _expr_of(mood, reply="", prev="") -> str:
    """统一表情出口：她自己在回复里挑的 mood 优先，非法/缺省才回落到文本推断。

    电脑桌宠的气泡、手机聊天页、手机悬浮球都吃这一个结果，才不会各挑一个。

"""
    m = str(mood or "").strip().lower()
    if m and m in _expression_ids():
        return m
    return _pick_expression(reply, prev)


def _speak_b64(text: str) -> str | None:
    """让插件把这句话合成语音，返回 data URI；失败就返回 None（文字照样能用）。
"""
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


def _voice_prune(keep: int = 200) -> None:
    """语音文件只留最近 keep 个，别让 assets/voice 无限长胖。
"""
    try:
        files = sorted(VOICE_DIR.glob("*.w*"), key=lambda p: p.stat().st_mtime)
        for old in files[:-keep]:
            old.unlink(missing_ok=True)
    except Exception:  # noqa: BLE001
        pass


def _voice_persist(audio_uri: str | None) -> str | None:
    """把 data:audio/... 的 base64 落成文件，返回 "/assets/voice/xxx.wav"。

    聊天历史里只放这个 URL：base64 一进 json 就是几十上百 KB，
    历史越攒越读不动，而静态文件走 /assets/ 直接就能放。

"""
    if not audio_uri or not audio_uri.startswith("data:"):
        return None
    try:
        head, _, b64 = audio_uri.partition(",")
        mime = head[len("data:"):].split(";")[0].lower() if ":" in head else "audio/wav"
        ext = ".mp3" if ("mpeg" in mime or "mp3" in mime) else ".wav"
        raw = base64.b64decode(b64)
        if not raw:
            return None
        VOICE_DIR.mkdir(parents=True, exist_ok=True)
        name = f"{int(time.time() * 1000)}{ext}"
        (VOICE_DIR / name).write_bytes(raw)
        _voice_prune()
        return f"/assets/voice/{name}"
    except Exception as exc:  # noqa: BLE001
        print(f"[chat] 语音落盘失败：{exc}", flush=True)
        return None


def _chat_attach_audio(url: str | None) -> None:
    """把语音文件 URL 挂到刚记下的那条助手消息上，历史里就能带出语音条。
"""
    if not url:
        return
    try:
        with CHAT_LOCK:
            hist = _chat_load()
            items = list(hist.get("items") or [])
            for row in reversed(items):
                if row.get("role") == "assistant":
                    row["audio"] = url
                    break
            hist["items"] = items
            _chat_save(hist)
    except Exception as exc:  # noqa: BLE001
        print(f"[chat] 语音挂到历史失败：{exc}", flush=True)


def call_dashboard(method: str, path: str, body=None, query: str = ""):
    """转发到 dashboard 原生 /api 路径（cron/persona），401 自动重登一次。
"""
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
    """根据当前平台 id 与用户 QQ 拼出 cron 目标会话。
"""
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
COMMITMENTS_FILE = (ROOT / "data" / "plugin_data" / "astrbot_plugin_qq_toolbox"
                    / "memory_v2" / "commitments.json")


def _read_json_file(path: Path):
    with open(path, "r", encoding="utf-8-sig") as fh:
        return json.load(fh)


def _commitments_payload():
    """承诺账簿的只读、脱敏视图；原始 tag/src 会话标识不出服务端。
"""
    raw = _read_json_file(COMMITMENTS_FILE)
    rows = raw if isinstance(raw, list) else raw.get("items", [])
    now = time.time()
    items = []
    summary = {"total": 0, "open": 0, "done": 0,
               "missed": 0, "cancelled": 0, "other": 0}

    def number(value):
        try:
            return float(value or 0)
        except (TypeError, ValueError):
            return 0.0

    for row in rows:
        if not isinstance(row, dict) or not row.get("cid"):
            continue
        status = str(row.get("status") or "open")
        summary["total"] += 1
        summary[status if status in ("open", "done", "missed", "cancelled")
                else "other"] += 1
        tag = str(row.get("tag") or "")
        src = str(row.get("src") or "")
        due_ts = number(row.get("due_ts"))
        end_ts = number(row.get("end_ts"))
        repeat = str(row.get("repeat") or "")
        if repeat not in ("", "daily", "weekly"):
            repeat = ""
        # 周期账的 due_ts 是模板锚点，不能用当前时间把它误判为逾期。
        overdue = (status == "open" and not repeat and due_ts > 0 and due_ts < now)
        items.append({
            "cid": str(row.get("cid"))[:64],
            "text": str(row.get("text") or "")[:240],
            "owner_label": "鑫鑫" if tag == "owner" else ("群聊" if tag.startswith("group:") else "联系人"),
            "source_kind": ("group" if ":GroupMessage:" in src else
                            "private" if ":FriendMessage:" in src else "other"),
            "due_ts": due_ts,
            "end_ts": end_ts,
            "due_text": str(row.get("due_text") or "")[:120],
            "kind": str(row.get("kind") or "plan")[:24],
            "status": status,
            "created_ts": number(row.get("created_ts")),
            "reminded_ts": number(row.get("reminded_ts")),
            "repeat": repeat,
            "anchor": str(row.get("anchor") or "start")[:16],
            "overdue": overdue,
        })
    # 待办按期限升序；其余按最近创建排序。没有明确时间的待办放在有时间的后面。
    items.sort(key=lambda x: (
        0 if x["status"] == "open" else 1,
        x["due_ts"] if x["status"] == "open" and x["due_ts"] else float("inf"),
        -x["created_ts"],
    ))
    return {"items": items, "summary": summary, "generated_at": now}


DEFAULT_TASK_CONTEXT = {
    "timezone": "Asia/Shanghai",
    # 下课时间不再由人手填：课表本来就不固定，写死一个点等于替她编出发时刻。
    # 没有课表时一律按"关门前 remind_before_close_minutes 分钟动身"排。
    "station_close": "23:00",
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
    """校验并合并写回 task_context.json，返回 (ok, message, merged)。
"""
    current = {}
    try:
        current = _read_json_file(TASK_CONTEXT_FILE)
    except (OSError, ValueError):
        current = {}
    merged = dict(DEFAULT_TASK_CONTEXT)
    merged.update({k: v for k, v in current.items() if k in DEFAULT_TASK_CONTEXT})
    errors = []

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
    """直接读图谱文件，返回记忆节点（只读，不经过会自行覆写的 engine）。
"""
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


_AUDIT_CACHE = {"ts": 0.0, "data": None}


def _audit_payload(compact=True):
    """审计看板数据：复用 ops/audit_board.py 的聚合函数，30 秒缓存。

    账本里 audit 已近千行，手机端会周期性刷，不缓存等于每两秒重读一遍磁盘。
    compact=True 给手机端：条数砍到 40、长文截断，payload 约 14 KB。

"""
    now = time.time()
    if _AUDIT_CACHE["data"] is not None and now - _AUDIT_CACHE["ts"] < 30:
        return _AUDIT_CACHE["data"]
    import importlib.util

    src = ROOT / "ops" / "audit_board.py"
    if not src.exists():
        raise RuntimeError("找不到 ops/audit_board.py")
    spec = importlib.util.spec_from_file_location("shihai_audit_board", str(src))
    if spec is None or spec.loader is None:
        raise RuntimeError("audit_board.py 无法加载")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    data = mod.build_payload(compact=compact)
    _AUDIT_CACHE["ts"] = now
    _AUDIT_CACHE["data"] = data
    return data


class Handler(BaseHTTPRequestHandler):
    server_version = "ShihaiConsole/1.0"

    def log_message(self, fmt, *args):  # 安静一点
        pass

    def _is_private_client(self) -> bool:
        """内网设备免 token：服务绑 0.0.0.0 但没有公网映射，
    内网互访（手机、同网段设备）不该被鉴权挡在 401 页。

"""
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
        # Tailscale 虚拟网段 100.64.0.0/10：手机走它连过来也是“自己人”
        if ip.startswith("100."):
            try:
                return 64 <= int(ip.split(".")[1]) <= 127
            except (IndexError, ValueError):
                return False
        return False

    # ==================== 时间曲线：history.jsonl 服务端聚合 ====================

    # 一转就卡死。这里在电脑上按「时间窗 + 桶宽」先算好平均值，手机只拿几百个点。
    SERIES_KEYS = ("happy", "sad", "angry", "fear", "surprise", "love",

                   # 「表达意愿度」= u − θ；「总体情绪强度」（‖e‖）删掉，它只是六维的换算。
                   "edrive", "r",
                   # 自主动手（内驱力）：探索欲/活跃度 + 想琢磨点什么
                   "boredom", "curiosity")

    def _drive_now(self) -> dict:
        """自主动手的两个参数（读插件算好的那份，不在这里重算）。

    插件行为层每轮看门狗会更新 self_drive_state.json 里的 boredom / curiosity，
    这里只读、只做四舍五入；文件不在（还没重启过插件）就返回空，曲线照旧。

"""
        p = ROOT / "data" / "plugin_data" / "shihai" / "self_drive_state.json"
        try:
            with open(p, "r", encoding="utf-8") as fh:
                d = json.load(fh)
        except (OSError, ValueError):
            return {}
        if not isinstance(d, dict):
            return {}
        out = {}
        for k in ("boredom", "curiosity"):
            try:
                out[k] = round(float(d.get(k) or 0.0), 4)
            except (TypeError, ValueError):
                continue
        return out

    def _series_payload(self, hours: int = 6, bucket: int = 60) -> dict:
        hours = max(1, min(72, int(hours)))
        bucket = max(10, min(3600, int(bucket)))
        now = int(time.time())
        since = now - hours * 3600
        path = BASE / "assets" / "history.jsonl"
        sums: dict = {}
        counts: dict = {}
        rows = 0
        latest: dict = {}
        last_t = since
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                # 先用字符串探一下 t，省掉绝大多数字典构造：这个文件已经有 14 万行
                mt = re.match(r'\{"t":\s*(\d+)', line)
                if not mt:
                    continue
                try:
                    t = int(mt.group(1))
                except ValueError:
                    continue
                if t < since:
                    continue
                try:
                    row = json.loads(line)
                except Exception:  # noqa: BLE001
                    continue
                if not isinstance(row, dict):
                    continue
                rows += 1
                last_t = max(last_t, t)
                b = t // bucket * bucket
                acc = sums.setdefault(b, {})
                cnt = counts.setdefault(b, {})
                for k in self.SERIES_KEYS:
                    v = row.get(k)
                    if k in ("happy", "sad", "angry", "fear", "surprise", "love"):
                        e = row.get("e") if isinstance(row.get("e"), dict) else {}
                        v = e.get(k, v)
                    if isinstance(v, (int, float)):
                        acc[k] = acc.get(k, 0.0) + float(v)
                        cnt[k] = cnt.get(k, 0) + 1
                latest = {
                    "t": t,
                    "happy": (row.get("e") or {}).get("happy", 0),
                    "sad": (row.get("e") or {}).get("sad", 0),
                    "angry": (row.get("e") or {}).get("angry", 0),
                    "fear": (row.get("e") or {}).get("fear", 0),
                    "surprise": (row.get("e") or {}).get("surprise", 0),
                    "love": (row.get("e") or {}).get("love", 0),
                    "edrive": row.get("edrive"), "r": row.get("r"),
                    "boredom": row.get("boredom"), "curiosity": row.get("curiosity"),
                }
        points = []
        for b in sorted(sums):
            out = {"t": b}
            for k, v in sums[b].items():
                n = counts[b].get(k) or 0
                if n:
                    out[k] = round(v / n, 4)
            points.append(out)
        # 时间轴别被稀疏段拉歪：保留最近 240 个桶（6h/60s=360，截断到 240 也够看）
        return {
            "status": "ok",
            "data": {
                "from": since, "to": last_t, "bucket": bucket, "hours": hours,
                "keys": list(self.SERIES_KEYS),
                "rows": rows, "points": points[-240:], "latest": latest,
            },
        }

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

    def do_HEAD(self):
        # 下载器有时先发 HEAD 探大小；只对 /dl/ 的安装包应，其它一律 404。
        if not self._check_access():
            self.send_response(401)
            self.end_headers()
            return
        path = self.path.split("?")[0]
        if path.startswith("/dl/"):
            self._serve_release(path[4:], head_only=True)
            return
        self.send_response(404)
        self.end_headers()

    def _serve_phone_image(self, f: Path):
        """列表图按 ?w= 缩成 JPEG；原图仍可在详情页打开。

        手机走 Tailscale 时，几张 1080p 长截图串行传原始 PNG 会明显发白屏。
        文件名带时间戳，列表缩略图可以在手机和中间网络缓存一天。
        """
        query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        try:
            width = int((query.get("w") or ["0"])[0])
        except ValueError:
            width = 0
        if width <= 0:
            self._send(200, f.read_bytes(), "image/png",
                       cache_control="private, max-age=86400")
            return
        width = max(160, min(width, 1440))
        try:
            import io
            from PIL import Image

            with Image.open(f) as im:
                im = im.convert("RGB")
                if im.width > width:
                    height = max(1, round(im.height * width / im.width))
                    im = im.resize((width, height), Image.LANCZOS)
                buf = io.BytesIO()
                im.save(buf, format="JPEG", quality=84, optimize=True,
                        progressive=True)
            self._send(200, buf.getvalue(), "image/jpeg",
                       cache_control="private, max-age=86400")
        except Exception:
            # 没装 Pillow 或图损坏时不要让列表整块空掉，退回原图。
            self._send(200, f.read_bytes(), "image/png",
                       cache_control="private, max-age=86400")

    def _serve_douyin_shot(self, name: str):
        """把小满刷抖音时的现场截图发给手机端。

        采集脚本把截图落在 ops/douyin_post/_browse 下，台账里只存文件名，
        这里按文件名取，取之前过一遍 basename，别让人拿 ../ 穿出去。
"""
        name = os.path.basename(urllib.parse.unquote(name or ""))
        if not name or not name.endswith(".png"):
            self._send(404, {"status": "error", "message": "没有这张图"})
            return
        f = ROOT / "ops" / "douyin_post" / "_browse" / name
        if not f.is_file():
            self._send(404, {"status": "error", "message": "截图已不在"})
            return
        try:
            self._serve_phone_image(f)
        except OSError as exc:
            self._send(500, {"status": "error", "message": f"读图失败：{exc}"})

    def _serve_douyin_post(self, name: str):
        """她发出去的图文作品，文件就是 data/douyin_media 下的 post_*.png。

        只认这个前缀，别的一律不给，免得整个媒体目录被当成静态目录读出去。
"""
        name = os.path.basename(urllib.parse.unquote(name or ""))
        if not name.startswith("post_") or not name.endswith(".png"):
            self._send(404, {"status": "error", "message": "没有这张图"})
            return
        f = ROOT / "data" / "douyin_media" / name
        if not f.is_file():
            self._send(404, {"status": "error", "message": "图不在了"})
            return
        try:
            self._serve_phone_image(f)
        except OSError as exc:
            self._send(500, {"status": "error", "message": f"读图失败：{exc}"})

    def _serve_release(self, name: str, head_only: bool = False):
        """把 releases 里的安装包发出去：分块写、支持 Range（手机下载器会断点续传）。
"""
        name = urllib.parse.unquote(name or "")

        # 粘贴到浏览器就变成 ...apk%C2%A0%E2%80%8B，白名单一比对就对不上。
        name = re.sub(r"[\u00a0\u200b-\u200f\u2028\u2029\ufeff\s]", "", name)
        name = os.path.basename(name)
        if name not in DL_ALLOW:
            # 浏览器把长链接截断成 dsh-go-1.3.0 这种前缀时，也尽量猜对
            cands = [a for a in DL_ALLOW
                     if name and (a.startswith(name) or name.startswith(a))]
            if len(cands) == 1:
                name = cands[0]
        if not name:
            self._send(200, _dl_index_html(), "text/html; charset=utf-8")
            return
        if name not in DL_ALLOW:
            self._send(404, {"status": "error", "message": "没有这个文件"})
            return
        f = RELEASES_DIR / name
        if not f.is_file():
            self._send(404, {"status": "error", "message": "文件不在"})
            return
        size = f.stat().st_size
        ctype = ("application/vnd.android.package-archive" if f.suffix == ".apk"
                 else "text/markdown; charset=utf-8")
        start, end, code = 0, size - 1, 200
        rng = str(self.headers.get("Range") or "")
        if rng.startswith("bytes="):
            part = rng[6:].split("-", 1)
            try:
                if part[0]:
                    start = int(part[0])
                if len(part) > 1 and part[1]:
                    end = int(part[1])
            except ValueError:
                start, end = 0, size - 1
            start = max(0, min(start, size - 1))
            end = max(0, min(end, size - 1))
            if start <= end:
                code = 206
            else:
                start, end = 0, size - 1
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(end - start + 1))
        self.send_header("Accept-Ranges", "bytes")
        if code == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.send_header("Content-Disposition", f'attachment; filename="{name}"')
        self.end_headers()
        if head_only:
            return
        left = end - start + 1
        try:
            with open(f, "rb") as fh:
                fh.seek(start)
                while left > 0:
                    chunk = fh.read(min(1 << 20, left))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    left -= len(chunk)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _send(self, code: int, payload, ctype="application/json; charset=utf-8",
              cache_control: str = "no-store"):
        raw = payload if isinstance(payload, bytes) else json.dumps(
            payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", cache_control)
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
    def _desk_sticker_save(self, body: dict) -> dict:
        """桥插件送来的贴纸（base64）落成本地图片，回一个 http 路径。
"""
        st = body.get("sticker")
        if not isinstance(st, dict) or not st.get("b64"):
            return body
        try:
            raw = base64.b64decode(str(st.get("b64")), validate=True)
        except Exception:  # noqa: BLE001
            return body
        if len(raw) < 32 or len(raw) > 4 * 1024 * 1024:
            return body
        ext = "jpg" if raw[:3] == b"\xff\xd8\xff" else "png"
        folder = BASE / "assets" / "stickers"
        try:
            folder.mkdir(parents=True, exist_ok=True)
            name = "m_" + os.urandom(4).hex() + "." + ext
            (folder / name).write_bytes(raw)
            body["sticker_url"] = "/assets/stickers/" + name
        except OSError as exc:
            print(f"[desk] 贴纸落盘失败：{exc}", flush=True)
        return body

    def _desk_reply_api(self):
        """POST /api/desk_reply?id=xxx —— 桥插件把她的回复送回本机。
"""
        rid = urllib.parse.parse_qs(
            urllib.parse.urlparse(self.path).query).get("id", [""])[0]
        body = self._desk_sticker_save(self._read_body() or {})
        # 分泡补发的第 2、3 条带 extra=true：只追加进聊天记录，不再去抢那个等待槽
        if bool(body.get("extra")):
            text = str(body.get("text") or "").strip()
            if text:
                _chat_append([], text, str(body.get("mood") or ""))
            self._send(200, {"status": "ok", "extra": True})
            return
        slot = None
        with DESK_LOCK:
            slot = DESK_PENDING.get(rid)
            if slot is not None:
                slot["data"] = body
                slot["ev"].set()
        if slot is None:
            # 流式模式（App 发了就不等回包）：没有等待槽，就把这条直接落进聊天记录，
            # 手机轮询 /api/chat/history?since= 会把它当新消息拣出来。
            # 分泡的第 2、3 条也走这里，所以顺序天然按到达时间排好。
            text = str(body.get("text") or "").strip()
            note = str(body.get("sticker_note") or "").strip()
            img = str(body.get("sticker_url") or "").strip()
            if text or note or img:
                expr = _expr_of(body.get("mood"), text, _last_expr())
                row_text = text or note or "［表情包］"
                with CHAT_LOCK:
                    hist = _chat_load()
                    items = list(hist.get("items") or [])
                    row = {"role": "assistant", "text": row_text,
                           "ts": time.time(), "expr": expr, "via": "qq"}
                    if img:
                        row["image"] = img
                    items.append(row)
                    hist["items"] = items[-400:]
                    hist["date"] = _today()
                    _chat_save(hist)
            self._send(200, {"status": "ok", "stream": True})
            return
        self._send(200, {"status": "ok"})

    def _chat_api(self):
        """POST /api/chat —— 拼人格 + 状态，调模型，必要时顺手合成语音。
"""
        body = self._read_body() or {}
        text = str(body.get("text") or "").strip()[:2000]
        if not text:
            self._send(400, {"status": "error", "message": "说点什么吧"})
            return
        want_voice = bool(body.get("voice"))
        # 一边陪看一边问「你看了些什么」：就地用画面段回答，不送进 QQ ——

        live_reply = _live_answer(text)
        if live_reply:
            try:
                _chat_append(
                    [{"role": "user", "text": text, "ts": time.time(),
                      "via": "qq", "kind": "live"}],
                    live_reply, _expr_of(None, live_reply, _last_expr()), kind="live")
            except Exception as exc:  # noqa: BLE001
                print(f"[live] 「看了什么」没落进记录：{exc}", flush=True)
            self._send(200, {"status": "ok", "stream": True, "rid": "live-eye"})
            return
        if CHAT_VIA_QQ and not body.get("wait", 1):
            # 流式：送进去就返回，不占着这个请求等她的回包。她的一句话（可能是好几条
            # 气泡）稍后经 /api/desk_reply 落进聊天记录，手机轮询拿 —— 于是连发几句、
            # 她边答边被打断，都跟 QQ 里的手感一致。
            try:
                # 「先安静一下 / 可以说话了」这类指令只在这条消息里生效，不动她的人设
                mute_note = (_live_mute_apply(text) + " " + _venue_note()).strip()
                rid = _bridge_inject(_chat_with_live(text, mute_note))
            except Exception as exc:  # noqa: BLE001
                print(f"[chat] 流式注入失败：{exc}", flush=True)
                self._send(200, {"status": "error",
                                 "message": f"桥接失败：{exc}"})
                return
            with CHAT_LOCK:
                hist = _chat_load()
                hist["date"] = _today()
                items = list(hist.get("items") or [])
                items.append({"role": "user", "text": text, "ts": time.time(),
                              "via": "qq"})
                hist["items"] = items[-400:]
                _chat_save(hist)
            _remember_memory(text)
            self._send(200, {"status": "ok", "stream": True, "rid": rid})
            return
        if CHAT_VIA_QQ:
            try:
                out = _bridge_chat(_chat_with_live(
            text, (_live_mute_apply(text) + " " + _venue_note()).strip()))
                reply = str(out.get("text") or "").strip()
                sticker_url = str(out.get("sticker_url") or "").strip()
                sticker_note = str(out.get("sticker_note") or "").strip()
                if reply or sticker_url or sticker_note:
                    expr = _expr_of(out.get("mood"), reply, _last_expr())
                    row_text = reply or sticker_note or "［表情包］"
                    reply = reply or row_text
                    # QQ 桥那边也可能带 <voice>：剥掉标签再展示，语音按她的意图合成
                    spoken = None
                    vm = re.search(r"<voice>(.*?)</voice>", reply, re.S | re.I)
                    if vm:
                        spoken = vm.group(1).strip()
                        reply = reply.replace(vm.group(0), spoken).strip()
                    with CHAT_LOCK:
                        hist = _chat_load()
                        hist["date"] = _today()
                        items = list(hist.get("items") or [])
                        items.append({"role": "user", "text": text, "ts": time.time(),
                                      "via": "qq"})
                        row = {"role": "assistant", "text": row_text, "ts": time.time(),
                               "expr": expr, "via": "qq"}
                        if sticker_url:
                            row["image"] = sticker_url
                        items.append(row)
                        hist["items"] = items[-400:]
                        _chat_save(hist)
                    _remember_memory(text)
                    audio = None
                    if spoken or want_voice:
                        try:
                            audio = _speak_b64(spoken or reply)
                        except Exception as exc:  # noqa: BLE001
                            print(f"[chat] 桥接语音合成失败：{exc}", flush=True)
                    _chat_attach_audio(_voice_persist(audio))
                    mood, _mline = _mood_brief()
                    self._send(200, {"status": "ok", "reply": reply, "audio": audio,
                                     "voice": bool(spoken), "mood": mood,
                                     "expr": expr, "image": sticker_url,
                                     "sticker_note": sticker_note, "via": "qq"})
                    return
                print("[chat] 桥接回了空文本，退回本机模型", flush=True)
            except Exception as exc:  # noqa: BLE001
                print(f"[chat] 桥接失败，退回本机模型：{exc}", flush=True)
        with CHAT_LOCK:
            hist = _chat_load()
            # 跨天不再清空，只把 date 推到今天；历史条目继续接着往下排。
            hist["date"] = _today()
            items = list(hist.get("items") or [])
            mood, mood_line = _mood_brief()
            parts = [PERSONA_BASE]
            live_note = _live_note()
            if live_note:
                parts.append(live_note)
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
            expr_rule = _expression_prompt(_last_expr())
            if expr_rule:
                parts.append(expr_rule)
            # 语音不是朗读按钮，是「这条我想让你听见」的决定：多数时候别用。
            parts.append(
                "只有当你真的想让他听到你的声音（撒娇、犯困、想唱歌、情绪上来时），"
                "才把这一整句原文包进 <voice> 和 </voice> 里；"
                "其余时候正常发文字，别加任何语音标记。"
            )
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
            reply, expr = _split_expression(reply)
            reply = (reply or "……嗯。").strip()
            # 她自己决定要不要用声音：只有把整句包进 <voice> 才会合成语音。

            spoken = None
            vm = re.search(r"<voice>(.*?)</voice>", reply, re.S | re.I)
            if vm:
                spoken = vm.group(1).strip()
                reply = reply.replace(vm.group(0), spoken).strip()
            items.append({"role": "user", "text": text, "ts": time.time()})
            items.append({"role": "assistant", "text": reply, "ts": time.time(),
                          "expr": expr})
            hist["items"] = items[-400:]
            _chat_save(hist)
        # 写回 memory_v2 放在锁外：add_fact 要落整份 fact.json，别占着聊天锁。
        # 只记他说的话不记自己的回复，跟 QQ 侧一致（那边冻的 event 也是以 owner 为主）。
        _remember_memory(text)
        audio = None
        if spoken or want_voice:
            try:
                audio = _speak_b64(spoken or reply)
            except Exception as exc:  # noqa: BLE001
                print(f"[chat] 合成语音失败，退回文字：{exc}", flush=True)
        _chat_attach_audio(_voice_persist(audio))
        self._send(200, {"status": "ok", "reply": reply, "audio": audio,
                         "voice": bool(spoken), "mood": mood, "expr": expr})

    def _voice_api(self, action: str):
        """POST /api/voice/{speak,sing} —— 文本进，base64 wav 出。
"""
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

    def _avatar_api(self):
        """GET/POST /api/avatar —— 查两张头像；POST {who, image(base64 png)} 换一张。
"""
        if self.command == "GET":
            rows = {}
            for who, name in AVATAR_NAMES.items():
                p = AVATAR_DIR / name
                rows[who] = {"url": f"/assets/avatars/{name}",
                             "ts": int(p.stat().st_mtime) if p.is_file() else 0}
            self._send(200, {"status": "ok", **rows})
            return
        body = self._read_body() or {}
        who = str(body.get("who") or "bot")
        if who not in AVATAR_NAMES:
            self._send(400, {"status": "error", "message": "who 只能是 bot 或 me"})
            return
        raw = body.get("image") or body.get("image_base64") or ""
        if not isinstance(raw, str) or not raw.strip():
            self._send(400, {"status": "error", "message": "没收到图片"})
            return
        if raw.startswith("data:"):
            raw = raw.partition(",")[2]
        try:
            data = base64.b64decode(raw, validate=False)
        except Exception:  # noqa: BLE001
            self._send(400, {"status": "error", "message": "base64 解不开"})
            return
        if not data.startswith(b"\x89PNG"):
            self._send(400, {"status": "error", "message": "只接受 PNG"})
            return
        if len(data) < 400 or len(data) > AVATAR_MAX_BYTES:
            self._send(400, {"status": "error",
                             "message": f"图大小不合适（{len(data)} 字节）"})
            return
        try:
            AVATAR_DIR.mkdir(parents=True, exist_ok=True)
            target = AVATAR_DIR / AVATAR_NAMES[who]
            target.write_bytes(data)
            self._send(200, {"status": "ok", "who": who,
                             "url": f"/assets/avatars/{target.name}",
                             "ts": int(target.stat().st_mtime), "bytes": len(data)})
        except Exception as exc:  # noqa: BLE001
            self._send(200, {"status": "error", "message": str(exc)[:120]})

    def _stt_api(self):
        """POST /api/voice/stt —— 把 multipart 原样转给插件的 voice/stt。
"""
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
        """POST /api/voice/cover —— {audio_base64} 转成 RVC 翻唱，回二进制 wav。
"""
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
        if path == "/api/ping":
            # 手机悬浮球用它找电脑：同一个局域网里换了 IP 也能自己摸回来。
            # 只回身份和端口，不带任何业务数据。
            self._send(200, {"status": "ok", "app": "shihai", "service": "console",
                             "port": PORT, "time": int(time.time())})
            return
        if path == "/api/expr":

            # 手机悬浮球轮询这里，就能跟桌宠保持一致。
            rec = _expr_now_read()
            self._send(200, {"status": "ok", "expr": rec["expr"], "ts": rec["ts"]})
            return
        if path == "/api/chess/state":
            # 手机棋盘拉状态：盘面 + 自己这一方能走的所有着法，一次给全。
            if _chess is None:
                self._send(200, {"status": "error",
                                 "message": f"棋盘服务没起来：{_CHESS_ERR}"})
                return
            try:
                self._send(200, _chess.snapshot())
            except Exception as exc:  # noqa: BLE001
                self._send(200, {"status": "error", "message": f"读棋局失败：{exc}"})
            return
        if path == "/api/phone/next":
            # 手机端来拉指令；没活就挂 2 秒，省得空转。
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            try:
                wait = max(0.0, min(10.0, float((q.get("wait") or ["2"])[0])))
            except ValueError:
                wait = 2.0
            task = _phone_take(wait)
            if task is None:
                self._send(200, {"status": "empty", "ts": int(time.time())})
            else:
                self._send(200, {"status": "task", "task": task})
            return
        if path == "/api/douyin/board":
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            try:
                limit = max(1, min(60, int((q.get("limit") or ["20"])[0])))
            except ValueError:
                limit = 20
            self._send(200, _douyin_board(limit))
            return
        if path.startswith("/douyin_shot/"):
            self._serve_douyin_shot(path[len("/douyin_shot/"):])
            return
        if path.startswith("/douyin_post/"):
            self._serve_douyin_post(path[len("/douyin_post/"):])
            return
        if path == "/api/phone/status":
            self._send(200, _phone_status())
            return
        if path.startswith("/dl/"):
            self._serve_release(path[4:])
            return
        if path == "/api/memory/recall":
            # dsh-Go 那个 MCP / 插件来取记忆：?q=关键词&limit=10&hours=24
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            try:
                limit = max(1, min(50, int((q.get("limit") or ["10"])[0])))
            except ValueError:
                limit = 10
            try:
                hours = max(0.0, float((q.get("hours") or ["0"])[0]))
            except ValueError:
                hours = 0.0
            rows = _bridge_recall((q.get("q") or [""])[0], limit, hours)
            self._send(200, {"status": "ok", "count": len(rows), "items": rows})
            return
        if path == "/api/notice":
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            try:
                since = int((q.get("since") or ["0"])[0])
            except ValueError:
                since = 0
            items, now = _notice_since(since)
            self._send(200, {"status": "ok", "items": items, "now": now})
            return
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
        if path == "/api/avatar":
            self._avatar_api()
            return
        if path == "/api/chat/history":
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            try:
                # 流式模式下手机每 1~2 秒拉一次：只要比上次新到的那条更新就返回。
                since = float((qs.get("since", [""])[0] or "").strip() or 0)
            except ValueError:
                since = 0.0
            with CHAT_LOCK:
                data = _chat_load()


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
            # 旧表情 id 已经不存在于新清单：统一回落到默认表情，前端不会 404/留白。
            ids = _expression_ids()
            default = _default_expression()
            items = []
            for item in (data.get("items") or [])[-200:]:
                if isinstance(item, dict) and item.get("expr") and item["expr"] not in ids:
                    item = dict(item)
                    item["expr"] = default
                try:
                    if since and float(item.get("ts") or 0) <= since:
                        continue
                except (TypeError, ValueError):
                    pass
                items.append(item)
            self._send(200, {"status": "ok", "date": data.get("date"),
                             "items": items, "mood": mood,
                             "now": time.time()})
            return
        if path == "/api/live/recap":
            # 「一起看」的回顾：只给段不给帧，最长两百来字。
            # 她要回忆"刚才你刷的什么"时取这一条，而不是五百帧原文。
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            try:
                minutes = float((qs.get("minutes", ["15"])[0] or "").strip() or 15)
            except ValueError:
                minutes = 15.0
            minutes = max(1.0, min(minutes, 240.0))
            self._send(200, _live_recap(minutes))
            return
        if path.startswith("/assets/"):
            target = (BASE / path.lstrip("/")).resolve()
            if BASE.resolve() in target.parents and target.is_file():
                ctype = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
                self._send(200, target.read_bytes(), ctype)
            else:
                self._send(404, {"status": "error", "message": "not found"})
            return
        if path.startswith("/expressions/"):
            expr_dir = (BASE / "expressions").resolve()
            target = (BASE / path.lstrip("/")).resolve()
            if (expr_dir == target.parent or expr_dir in target.parents) and target.is_file():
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
                # 自主动手：把插件算好的「探索欲（活跃度）/ 想琢磨点什么」
                # 塞进 state，观测台实时区和遥测录制都从这一份读，不各算一遍。
                try:
                    if isinstance(payload, dict) and isinstance(payload.get("state"), dict):
                        payload["state"].update(self._drive_now())
                except Exception:  # noqa: BLE001 - 注入失败不能拖垮状态接口
                    pass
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
        if path == "/api/audit":
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            full = qs.get("full", ["0"])[0] == "1"
            try:
                self._send(200, {"status": "ok", "board": _audit_payload(compact=not full)})
            except Exception as e:  # noqa: BLE001
                self._send(200, {"status": "error", "message": str(e), "board": {}})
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
        if path == "/api/series":
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            try:
                hours = int(qs.get("hours", ["6"])[0])
                bucket = int(qs.get("bucket", ["60"])[0])
            except ValueError:
                hours, bucket = 6, 60
            try:
                self._send(200, self._series_payload(hours, bucket))
            except Exception as e:  # noqa: BLE001
                self._send(200, {"status": "error", "message": str(e),
                                 "data": {"points": [], "latest": {}}})
            return
        if path == "/api/cron_defaults":
            self._send(200, {"status": "ok", "session": _default_session()})
            return
        if path == "/api/commitments":
            try:
                self._send(200, {"status": "ok", "data": _commitments_payload()})
            except Exception as e:  # noqa: BLE001
                self._send(200, {"status": "error", "message": str(e),
                                 "data": {"items": [], "summary": {}}})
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
        if self.path.split("?")[0].startswith("/api/zhizhang/"):
            from zhizhang_service import send_json
            send_json(self, 403, {"error": "denied"})
            return
        if not self._check_access():
            self._send(401, {"status": "error", "message": "unauthorized"})
            return
        path = self.path.split("?")[0]
        if path in ("/api/chess/move", "/api/chess/new"):
            # 手机棋盘提交一步 / 重开一局。引擎回着在服务端算完才返回。
            if _chess is None:
                self._send(200, {"status": "error",
                                 "message": f"棋盘服务没起来：{_CHESS_ERR}"})
                return
            try:
                if path.endswith("/new"):
                    out = _chess.new_game()
                else:
                    out = _chess.move(self._read_body() or {})
            except Exception as exc:  # noqa: BLE001
                out = {"status": "error", "message": f"这一步没走成：{exc}"}
            self._send(200, out)
            return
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
            # 真的落账：解析快递字段并写进信使账本，任务引擎下一轮就会建待办、发提醒
            try:
                ing = _sms_ingest(frm, content)
            except Exception as exc:  # noqa: BLE001
                ing = {"ok": False, "reason": f"落账异常：{exc}"}
            self._send(200, {"code": 0, "msg": "ok",
                             "express": bool(ing.get("express")),
                             "recorded": bool(ing.get("ok")),
                             **({"reason": ing["reason"]} if ing.get("reason") else {})})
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
        if path == "/api/desk_reply":
            self._desk_reply_api()
            return
        if path == "/api/expr":
            # 桌宠那边手动换了表情，写一份「当前脸」，手机悬浮球轮询时读它。
            body = self._read_body() or {}
            expr = str(body.get("expr") or "").strip().lower()
            if expr not in _expression_ids():
                self._send(400, {"status": "error", "message": "不认识的表情",
                                 "moods": sorted(_expression_ids())})
                return
            rec = _expr_now_write(expr)
            self._send(200, {"status": "ok", "expr": rec["expr"], "ts": rec["ts"]})
            return
        if path == "/api/memory/ingest":
            # dsh-Go 那边聊完一轮写进来：{role, text, ts?, source?, kind?}
            body = self._read_body() or {}
            rec = _bridge_append(body.get("role"), body.get("text"),
                                body.get("ts"), body.get("source") or "dshgo",
                                body.get("kind") or "")
            self._send(200 if rec.get("status") == "ok" else 400, rec)
            return
        if path == "/api/phone/action":
            # 小满（AstrBot 的 phone_control 工具）把动作塞进来，等手机执行完再回。
            body = self._read_body() or {}
            action = str(body.get("action") or "").strip()
            try:
                wait = float(body.get("wait", PHONE_WAIT))
            except (TypeError, ValueError):
                wait = PHONE_WAIT
            try:
                res = _phone_enqueue(action, body.get("args") or {},
                                     str(body.get("note") or ""), wait)
            except ValueError as e:
                self._send(400, {"status": "error", "message": str(e)})
                return
            self._send(200, res)
            return
        if path == "/api/phone/result":
            # 手机执行完回执：{id, ok, detail}
            body = self._read_body() or {}
            tid = str(body.get("id") or "").strip()
            known = _phone_finish(tid, bool(body.get("ok")),
                                  str(body.get("detail") or ""))
            self._send(200, {"status": "ok" if known else "unknown", "id": tid})
            return
        if path == "/api/notice":
            body = self._read_body() or {}
            title = str(body.get("title") or "识海提醒").strip()[:40]
            text = str(body.get("body") or body.get("text") or "").strip()[:1200]
            if not text:
                self._send(400, {"status": "error", "message": "提醒正文不能为空"})
                return
            item = _notice_push(title, text, str(body.get("expr") or "").strip()[:30])
            self._send(200, {"status": "ok", "id": item["id"], "ts": item["ts"]})
            return
        if path == "/api/avatar":
            self._avatar_api()
            return
        if path == "/api/chat":
            self._chat_api()
            return
        if path == "/api/vision":
            _vision_api(self)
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


def _prewarm_chess() -> None:
    """开机就把棋盘那套插件模块 import 好。

    为什么：chess_service.core 第一次调用要 import 整个行为插件（含 LLM 客户端等），
    （「连不上：TimeoutException after 0:00:06」），同时观测台的 /api/ping

"""
    if _chess is None:
        return
    try:
        t0 = time.time()
        _chess.snapshot()
        print(f"[识海控制台] 棋盘预热完成 {time.time() - t0:.1f}s", flush=True)
    except Exception as exc:  # noqa: BLE001 - 预热失败不能拦住服务
        print(f"[识海控制台] 棋盘预热失败：{exc}", flush=True)


def _start_zhizhang():
    settings = _scfg.get("zhizhang", {})
    if os.environ.get("ZHIZHANG_VERIFIED") != "1" and not settings.get("enabled"):
        return None
    try:
        import sys
        directory = DATA_ROOT / "data" / "zhizhang"
        if settings.get("enabled") is True:
            os.environ["ZHIZHANG_VERIFIED"] = "1"
            os.environ["ZHIZHANG_TLS_CERT"] = str(directory / "cert.pem")
            os.environ["ZHIZHANG_TLS_KEY"] = str(directory / "key.pem")
            os.environ["ZHIZHANG_HOST"] = settings.get("host", "127.0.0.1")
            os.environ["ZHIZHANG_RETENTION"] = settings.get("retention", "服务商保留期未核实")
        plugins = BASE.parent / "plugins"
        if not plugins.is_dir():
            plugins = DATA_ROOT / "data" / "plugins"
        sys.path.insert(0, str(plugins))
        from zhizhang_core import start_team

        def state():
            status, payload = call_plugin("GET", "state")
            if status != 200 or payload.get("status") != "ok":
                raise RuntimeError("心智状态暂不可用")
            return payload["state"]

        return start_team(_llm_config, state, directory, ROLE_NAME)
    except Exception as exc:
        print(f"[知帐] 安全通道未启动（{type(exc).__name__}）", flush=True)
        return None


def main():
    if not CONFIG_FILE.exists():
        raise SystemExit(f"找不到 AstrBot 配置：{CONFIG_FILE}")
    print(f"[识海控制台] 服务地址 http://{HOST}:{PORT}/")
    print(f"[识海控制台] 数据来源 {ASTRBOT}/api/plug/{PLUGIN}/state")
    threading.Thread(target=_prewarm_chess, name="chess-prewarm", daemon=True).start()
    with ThreadingHTTPServer((HOST, PORT), Handler) as server:
        ledger = _start_zhizhang()
        try:
            server.serve_forever()
        finally:
            if ledger:
                ledger.shutdown()
                ledger.server_close()


if __name__ == "__main__":
    main()
