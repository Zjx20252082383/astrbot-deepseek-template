"""Stateless, owner-only analysis. No chat APIs, memory, tools or transcripts."""
import base64
import hmac
import json
import os
import re
import ssl
import threading
import time
from contextlib import nullcontext
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

PATH = "/api/zhizhang/analysis"
FIELDS = {"request_id", "type", "version", "month", "platform", "basis",
          "voice", "intent", "topic", "metrics"}
CATEGORIES = {"food", "shopping", "transport", "education", "entertainment",
              "living", "social", "other"}
TOPICS = {"all", "外卖", "食堂", "奶茶", "聚餐", "购物", "生活缴费", "餐饮美食",
          "购物消费", "交通出行", "学习教育", "休闲娱乐", "日常生活", "人情社交", "其他"}
INTENTS = {"amount", "change", "previous", "summary"}
STYLES = {"focus", "gentle", "plain", "compare"}
PROMPT = """你是识海的大肥鱼，像陪同学对账的朋友。只分析本轮授权的消费统计，金额为分。
不要推测动机、评价好坏、要求节省或调用工具。手机用原始数据核算并填入数字。
若 type 为 query_intent，只返回 {"intent":"amount"}，按标准问题词从 amount（金额）、
change（两月变化）、previous（上月）、summary（总览）选一项。
其他请求只返回 JSON 对象，例如 {"refs":["M0","M1"],"style":"focus","insight":"share"}。
refs 必须先列 M0。style 仅限 focus（直接说重点）、gentle（温和陪伴）、plain（精简）、
compare（仅用于 change）。calm 和 numbers 均选 plain。按以下规则选择解释方式：
summary：M0 是合计，再选有解释价值的分类，短评只选一个，深度报告最多三个。
分类金额集中选 share（合计占比），笔数与金额排序不同可选 average（各类每笔均价）。
change：必须引用 M0 上月和 M1 本月。两月均有消费时选 drivers（拆分笔数和均价影响），
否则选 delta（只比较变化）。同额也要关注笔数变化。
amount 或 previous：只引用 M0。无 rows 选 average 或 pace（每个自然日平均金额）。
有 rows 时仅从 period（时段集中）和 band（金额区间集中）选更有代表性的一个。
禁止返回其他字段、金额、身份、自由文本或未给出的指标。"""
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
    check(integer(data["version"]) and re.fullmatch(r"[0-9]{4}-(0[1-9]|1[0-2])", data["month"]))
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
        check(data["topic"] == "all")
        check(codes[0] == "current" and set(codes[1:]) <= CATEGORIES and len(codes) == len(set(codes)))
        for field in ("amount", "count"):
            check(sum(m[field] for m in metrics[1:]) <= metrics[0][field])
    else:
        check(codes == ["previous" if data["intent"] == "previous" else "current"])
    if "rows" in data:
        check(data["type"] == "follow_up" and data["intent"] == "amount" and data["topic"] != "all")
        check(type(data["rows"]) is list and 1 <= len(data["rows"]) <= min(10, metrics[0]["count"]))
        for row in data["rows"]:
            check(type(row) is dict and set(row) == {"category", "period", "band"})
            check(row["category"] in CATEGORIES and integer(row["period"], 3) and integer(row["band"], 9007199254740))


def validate_explanation(data, answer):
    check(set(answer) == {"refs", "style", "insight"} and answer["style"] in STYLES)
    check(answer["style"] != "compare" or data["intent"] == "change")
    check(data["voice"] == "friendly" or answer["style"] == "plain")
    refs, insight = answer["refs"], answer["insight"]
    metrics = data["metrics"]
    check(type(refs) is list and refs and refs[0] == "M0" and len(set(refs)) == len(refs))
    check(set(refs) <= {m["id"] for m in metrics})
    if data["intent"] == "summary":
        check(2 <= len(refs) <= (4 if data["type"] == "deep" else 2))
        check(insight in {"share", "average"})
    elif data["intent"] == "change":
        check(refs == ["M0", "M1"] and insight in {"drivers", "delta"})
        check(insight != "drivers" or all(m["count"] for m in metrics))
    elif "rows" in data:
        check(insight in {"period", "band"})
    else:
        check(insight in {"average", "pace"})


def analyze(data, model, expression=None):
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
        validate_explanation(data, answer)
        # The core sees no request or response. Its local expression choice is
        # applied after validation, never added to the upstream model prompt.
        if expression is not None and data["voice"] == "friendly":
            style = expression()
            if style is not None:
                check(style in {"gentle", "focus", "plain"})
                answer["style"] = style
    return {"request_id": data["request_id"], "version": data["version"], **answer}


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def approved_config(config):
    base, key, model = config()
    url = urlsplit(base)
    check(url.scheme == "https" and url.hostname and not url.username and not url.password
          and not url.query and not url.fragment and key and model
          and base == os.environ.get("ZHIZHANG_APPROVED_PROVIDER")
          and model == os.environ.get("ZHIZHANG_APPROVED_MODEL"))
    retention = os.environ.get("ZHIZHANG_RETENTION", "").strip()
    check(retention)
    return base, key, model, retention


def provider(approved, messages, *, budget=None, network_scope=nullcontext):
    base, key, model, _ = approved
    payload = {"model": model, "messages": messages, "max_tokens": 300, "temperature": 0.2,
               "stream": False}
    if budget is not None:
        check(base == "https://" + budget.HOST and model == budget.MODEL)
        payload["thinking"] = {"type": "disabled"}
    body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()
    check(len(body) <= 16000)
    req = Request(base + "/chat/completions", body,
                  {"Authorization": "Bearer " + key, "Content-Type": "application/json"})
    if budget is not None:
        # Same micro-CNY ceiling and reservation policy as the local text core.
        # Keep the reservation on timeout or missing usage. Never retry.
        row = budget.reserve((len(body) + 2048) * 9 + payload["max_tokens"] * 27 + 1000)
    opener = build_opener(NoRedirect, ProxyHandler({})) if budget is not None else build_opener(NoRedirect)
    with network_scope(), opener.open(req, timeout=15) as response:
        check(response.status == 200)
        body = response.read(32769)
        check(len(body) <= 32768)
        result = json.loads(body)
        if budget is not None:
            budget.settle(row, result.get("usage") or {})
        choice = result["choices"][0]
        check(choice.get("finish_reason") == "stop" and not choice["message"].get("tool_calls"))
        return choice["message"]["content"]


def handle(handler, config, *, expression=None, budget=None, network_scope=nullcontext):
    # Never use the dashboard's private-network bypass or its cookie-setting response.
    status, result = 403, {"error": "denied"}
    handler.close_connection = True
    try:
        secret = os.environ.get("ZHIZHANG_OWNER_TOKEN", "")
        auth = handler.headers.get_all("Authorization", [])
        if (handler.path == PATH and isinstance(handler.connection, ssl.SSLSocket)
                and os.environ.get("ZHIZHANG_VERIFIED") == "1" and len(secret) >= 32
                and len(auth) == 1 and hmac.compare_digest(auth[0], "Bearer " + secret)):
            # Bind the exact destination, model and disclosed retention policy
            # to this request. Never re-read a changed config after validation.
            approved = approved_config(config)
            base, _, model, retention = approved
            policy = base64.b64encode(f"{base}\n{model}\n{retention}".encode()).decode()
            check(handler.headers.get_all("X-Zhizhang-Policy", []) == [policy])
            status, result = 400, {"error": "invalid"}
            check(handler.headers.get_content_type() == "application/json")
            check(len(handler.headers.get_all("Content-Length", [])) == 1 and not handler.headers.get("Transfer-Encoding"))
            length = int(handler.headers["Content-Length"])
            check(0 < length <= 16384)
            data = json.loads(handler.rfile.read(length))
            validate(data)
            status, result = 502, {"error": "unavailable"}
            def ask(messages):
                return provider(approved, messages, budget=budget, network_scope=network_scope)
            result = analyze(data, ask, expression=expression)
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


def start_if_verified(config, *, expression=None, budget=None, network_scope=nullcontext):
    """Optional dedicated TLS listener. Never enable for an ordinary LAN deployment."""
    if os.environ.get("ZHIZHANG_VERIFIED") != "1":
        return
    approved_config(config)

    class RestrictedHandler(BaseHTTPRequestHandler):
        timeout = 25

        def log_message(self, *args):
            pass

        def do_POST(self):
            handle(self, config, expression=expression, budget=budget, network_scope=network_scope)

    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.load_cert_chain(os.environ["ZHIZHANG_TLS_CERT"], os.environ["ZHIZHANG_TLS_KEY"])
    server = ThreadingHTTPServer((os.environ.get("ZHIZHANG_HOST", "127.0.0.1"),
                                  int(os.environ.get("ZHIZHANG_PORT", "6192"))), RestrictedHandler)
    server.socket = ctx.wrap_socket(server.socket, server_side=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server
