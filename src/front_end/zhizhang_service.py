"""Stateless, owner-only analysis. No chat APIs, memory, tools or transcripts."""
import hmac
import json
import os
import re
import ssl
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

PATH = "/api/zhizhang/analysis"
FIELDS = {"request_id", "type", "version", "month", "platform", "basis",
          "voice", "intent", "topic", "metrics"}
CATEGORIES = {"food", "shopping", "transport", "education", "entertainment",
              "living", "social", "other"}
TOPICS = {"all", "外卖", "食堂", "奶茶", "聚餐", "购物", "生活缴费", "餐饮美食",
          "购物消费", "交通出行", "学习教育", "休闲娱乐", "日常生活", "人情社交", "其他"}
INTENTS = {"amount", "change", "previous", "summary"}
STYLES = {"focus", "gentle", "plain", "compare"}
PROMPT = """你是大肥鱼，只分析本轮授权的消费统计，不调用任何工具，不推断生活动机。
以分为单位。优先选择对问题重要的证据，按影响排序。简评最多两项，深度分析可多选。
只返回 JSON 对象 {"refs":["M0"],"style":"plain"}，refs 只能引用给出的指标。
风格限 focus、gentle、plain、compare，compare 仅用于变化。要求精简时用 plain。
若 type 为 query_intent，只返回 {"intent":"amount"}，从 amount、change、previous、summary
中根据给出的标准问题词选择意图。不要输出金额、身份、自由文本或额外字段。"""
_seen = {}
_lock = threading.Lock()


def check(ok):
    if not ok:
        raise ValueError("invalid")


def integer(n, maximum=9007199254740991):
    return type(n) is int and 0 <= n <= maximum


def validate(data):
    check(isinstance(data, dict) and set(data) in (FIELDS, FIELDS | {"rows"}, FIELDS | {"terms"}))
    check(re.fullmatch(r"[A-Za-z0-9_-]{22}==", data["request_id"]))
    check(integer(data["version"]) and re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", data["month"]))
    check(data["type"] in {"brief", "deep", "follow_up", "query_intent"})
    check(data["platform"] in {"wechat", "alipay", "combined"})
    check(data["basis"] in {"daily", "total"} and data["voice"] in {"friendly", "calm", "numbers"})
    check(data["topic"] in TOPICS and data["intent"] in INTENTS)
    metrics = data["metrics"]
    check(type(metrics) is list)
    if data["type"] == "query_intent":
        terms = data.get("terms")
        check(type(terms) is list and 1 <= len(terms) <= 8 and not metrics)
        check(all(t in {"贵", "多", "省", "上个月", "以前", "变化", "花钱", "几次", "比例", "开支", "对比", "过去", "吃饭"} for t in terms))
        return
    check("terms" not in data and 1 <= len(metrics) <= 9)
    if data["type"] in {"brief", "deep"}:
        check(data["intent"] == "summary" and data["topic"] == "all")
    if data["type"] == "brief":
        check(len(metrics) <= 3)
    for i, metric in enumerate(metrics):
        check(type(metric) is dict and set(metric) == {"id", "amount", "count", "code"})
        check(metric["id"] == f"M{i}" and metric["code"] in CATEGORIES | {"current", "previous"})
        check(integer(metric["amount"]) and integer(metric["count"], 10000000))
    codes = [m["code"] for m in metrics]
    if data["intent"] == "change":
        check(codes == ["previous", "current"])
    elif data["intent"] == "summary":
        check(codes[0] == "current" and set(codes[1:]) <= CATEGORIES and len(codes) == len(set(codes)))
    else:
        check(codes == ["previous" if data["intent"] == "previous" else "current"])
    if "rows" in data:
        check(data["type"] == "follow_up" and data["intent"] == "amount" and data["topic"] != "all")
        check(type(data["rows"]) is list and 1 <= len(data["rows"]) <= min(10, metrics[0]["count"]))
        for row in data["rows"]:
            check(type(row) is dict and set(row) == {"category", "period", "band"})
            check(row["category"] in CATEGORIES and integer(row["period"], 3) and integer(row["band"], 9007199254740))


def analyze(data, model):
    validate(data)
    with _lock:
        now = time.monotonic()
        for key in [k for k, expiry in _seen.items() if expiry < now]:
            del _seen[key]
        check(data["request_id"] not in _seen and len(_seen) < 2048)
        _seen[data["request_id"]] = now + 300
    # Neither request IDs nor local version numbers are sent to the provider.
    public = {k: v for k, v in data.items() if k not in {"request_id", "version"}}
    answer = json.loads(model([{"role": "system", "content": PROMPT},
                               {"role": "user", "content": json.dumps(public, ensure_ascii=False)}]))
    check(type(answer) is dict)
    if data["type"] == "query_intent":
        check(set(answer) == {"intent"} and answer["intent"] in INTENTS)
    else:
        check(set(answer) == {"refs", "style"} and answer["style"] in STYLES)
        check(answer["style"] != "compare" or data["intent"] == "change")
        refs = answer["refs"]
        check(type(refs) is list and refs and len(set(refs)) == len(refs))
        check(set(refs) <= {m["id"] for m in data["metrics"]})
    return {"request_id": data["request_id"], "version": data["version"], **answer}


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def provider(config, messages):
    base, key, model = config()
    url = urlsplit(base)
    check(url.scheme == "https" and url.hostname and not url.username and not url.password
          and not url.query and not url.fragment and key and model
          and base == os.environ.get("ZHIZHANG_APPROVED_PROVIDER"))
    payload = {"model": model, "messages": messages, "max_tokens": 300, "temperature": 0.2}
    req = Request(base + "/chat/completions", json.dumps(payload).encode(),
                  {"Authorization": "Bearer " + key, "Content-Type": "application/json"})
    with build_opener(NoRedirect).open(req, timeout=15) as response:
        return json.loads(response.read(32768))["choices"][0]["message"]["content"]


def handle(handler, config):
    # Never use the dashboard's private-network bypass or its cookie-setting response.
    status, result = 403, {"error": "denied"}
    handler.close_connection = True
    try:
        secret = os.environ.get("ZHIZHANG_OWNER_TOKEN", "")
        auth = handler.headers.get_all("Authorization", [])
        if (handler.path == PATH and isinstance(handler.connection, ssl.SSLSocket)
                and os.environ.get("ZHIZHANG_VERIFIED") == "1" and len(secret) >= 32
                and len(auth) == 1 and hmac.compare_digest(auth[0], "Bearer " + secret)):
            status, result = 400, {"error": "invalid"}
            check(handler.headers.get_content_type() == "application/json")
            check(len(handler.headers.get_all("Content-Length", [])) == 1 and not handler.headers.get("Transfer-Encoding"))
            length = int(handler.headers["Content-Length"])
            check(0 < length <= 16384)
            data = json.loads(handler.rfile.read(length))
            validate(data)
            status, result = 502, {"error": "unavailable"}
            result = analyze(data, lambda messages: provider(config, messages))
            status = 200
    except Exception:
        pass  # Do not log provider exceptions, bodies, credentials or raw questions.
    body = json.dumps(result).encode()
    handler.send_response_only(status)
    handler.send_header("Content-Type", "application/json")
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("Cache-Control", "no-store")
    handler.end_headers()
    handler.wfile.write(body)


def start_if_verified(config):
    """Optional dedicated TLS listener. Never enable for an ordinary LAN deployment."""
    if os.environ.get("ZHIZHANG_VERIFIED") != "1":
        return

    class RestrictedHandler(BaseHTTPRequestHandler):
        timeout = 25

        def log_message(self, *args):
            pass

        def do_POST(self):
            handle(self, config)

    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.load_cert_chain(os.environ["ZHIZHANG_TLS_CERT"], os.environ["ZHIZHANG_TLS_KEY"])
    server = ThreadingHTTPServer((os.environ.get("ZHIZHANG_HOST", "127.0.0.1"),
                                  int(os.environ.get("ZHIZHANG_PORT", "6192"))), RestrictedHandler)
    server.socket = ctx.wrap_socket(server.socket, server_side=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
