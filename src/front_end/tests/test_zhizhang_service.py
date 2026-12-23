import base64
import contextlib
import io
import json
import os
import secrets
import socket
import ssl
import sys
import unittest
from email.message import Message
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "plugins"))
from astrbot_plugin_shihai.mind.state import MindState
from astrbot_plugin_shihai_guard.guard.persona import style_params
import zhizhang_core as core
import zhizhang_service as service

CONFIG = ("https://model.invalid/v1", "test-key", "test-model")
ENV = {"ZHIZHANG_VERIFIED": "1", "ZHIZHANG_OWNER_TOKEN": "x"*40,
       "ZHIZHANG_APPROVED_PROVIDER": CONFIG[0], "ZHIZHANG_APPROVED_MODEL": CONFIG[2],
       "ZHIZHANG_RETENTION": "仅本机测试"}
POLICY = base64.b64encode(f"{CONFIG[0]}\n{CONFIG[2]}\n仅本机测试".encode()).decode()
ANSWER = '{"refs":["M0"],"style":"plain","insight":"pace"}'


def payload(**changes):
    return dict({"request_id": secrets.token_urlsafe(16) + "==", "type": "follow_up",
                 "month": "2026-12", "version": 4, "platform": "combined", "basis": "daily",
                 "voice": "friendly", "intent": "amount", "topic": "外卖",
                 "metrics": [{"id": "M0", "code": "current", "amount": 33600, "count": 14}]},
                **changes)


class AnalysisTests(unittest.TestCase):
    def test_consult_only_current_question_and_approved_aggregates(self):
        query = payload(type="consult", question="我只能换五顿，还有办法吗？",
                        constraints={"goal": 10000, "limit": 10, "keep": ["奶茶"]},
                        metrics=[{"code": "food", "amount": 72000, "count": 35}])
        del query["intent"]
        response = dict(action="save", focus="外卖", goal=None, limit=5,
                        protect=[], method="auto", comment="可以先看看有没有能推迟的购物。")
        model = Mock(return_value=json.dumps(response))
        answer = service.analyze(query, model, lambda: "gentle")
        self.assertEqual(answer["limit"], 5)
        self.assertEqual(answer["style"], "gentle")
        sent = json.loads(model.call_args.args[0][1]["content"])
        self.assertEqual(sent, {k: v for k, v in query.items() if k not in {"version", "request_id"}})
        for changes in (dict(question="联系我13812345678"), dict(question="我的订单"),
                        dict(rows=[]), dict(history=[]), dict(constraints={"goal": -1}),
                        dict(constraints={"keep": ["私人商家"]})):
            with self.assertRaises(ValueError):
                service.validate({**query, **changes})
        for changes in (dict(limit=True), dict(goal=-10), dict(focus="张三"), dict(amount=10)):
            with self.assertRaises(ValueError):
                service.consultation_result({**response, **changes}, query, None)
        for comment in ("预计节省999元", "已创建计划", "支出偏高"):
            safe = service.consultation_result({**response, "comment": comment}, query, None)
            self.assertEqual(safe["comment"], "")
            self.assertEqual(safe["limit"], 5)

    def test_core_style_is_local_and_user_voice_wins(self):
        state = MindState("unused")
        state.last_ego = {"private-marker": "private-marker"}
        state.psi.update(A=0.1, E=0.9)
        expression = Mock(side_effect=lambda: core.expression_for(state, style_params))
        model = Mock(return_value=ANSWER)
        first = service.analyze(payload(), model, expression)
        self.assertEqual(first["style"], "focus")
        state.e["sad"] = .8
        second = service.analyze(payload(), model, expression)
        self.assertEqual(second["style"], "gentle")
        self.assertEqual(first["refs"], second["refs"])
        self.assertEqual(model.call_args_list[0], model.call_args_list[1])
        self.assertNotIn("private-marker", str(model.call_args_list))
        state.e["sad"] = 0
        state.psi["A"] = 1
        self.assertEqual(service.analyze(payload(), model, expression)["style"], "gentle")
        self.assertEqual(service.analyze(payload(voice="numbers"), model, expression)["style"], "plain")
        self.assertEqual(expression.call_count, 3)
        state.psi["A"] = float("nan")
        with self.assertRaises(ValueError):
            core.expression_for(state, style_params)

    @patch.object(core, "start_if_verified")
    def test_owner_bridge_disabled_by_default_and_reuses_core_budget(self, start):
        budget = Mock(HOST="api.deepseek.com", MODEL="deepseek-v4-pro", LIMIT=4800000)
        budget.credential.return_value = "synthetic"
        engine = SimpleNamespace(state=MindState("unused"))
        with patch.dict(os.environ, {}, clear=True):
            self.assertIsNone(core.start_for_owner(engine, style_params, budget))
            budget.credential.assert_not_called()
            os.environ["ZHIZHANG_VERIFIED"] = "1"
            budget.used.return_value = budget.LIMIT
            with self.assertRaises(ValueError):
                core.start_for_owner(engine, style_params, budget)
            start.assert_not_called()
            budget.used.return_value = 100
            core.start_for_owner(engine, style_params, budget)
            self.assertIs(start.call_args.kwargs["budget"], budget)
            self.assertEqual(start.call_args.args[0](), ("https://api.deepseek.com", "synthetic", budget.MODEL))
            self.assertEqual(start.call_args.kwargs["expression"](), "gentle")

    @patch.object(service, "build_opener")
    def test_budget_before_request_and_usage_settlement(self, opener):
        budget = Mock(HOST="model.invalid/v1", MODEL="test-model")
        approved = (*CONFIG, "test")
        events = []

        @contextlib.contextmanager
        def network():
            events.append("open")
            try:
                yield
            finally:
                events.append("close")

        budget.reserve.side_effect = ValueError()
        with self.assertRaises(ValueError):
            service.provider(approved, [], budget=budget, network_scope=network)
        self.assertEqual(events, [])
        opener.assert_not_called()
        budget.reserve.side_effect = None
        response = opener.return_value.open.return_value.__enter__.return_value
        response.status = 200
        usage = {"prompt_tokens": 20, "completion_tokens": 12}
        response.read.return_value = json.dumps({
            "usage": usage, "choices": [{"finish_reason": "stop", "message": {"content": ANSWER}}]
        }).encode()
        self.assertEqual(service.provider(approved, [], budget=budget, network_scope=network), ANSWER)
        self.assertEqual(events, ["open", "close"])
        self.assertTrue(any(isinstance(item, service.ProxyHandler) and item.proxies == {}
                            for item in opener.call_args.args))
        budget.settle.assert_called_once_with(budget.reserve.return_value, usage)
        opener.return_value.open.side_effect = TimeoutError()
        with self.assertRaises(TimeoutError):
            service.provider(approved, [], budget=budget, network_scope=network)
        self.assertEqual(events, ["open", "close"] * 2)
        self.assertEqual(opener.return_value.open.call_count, 2)
        self.assertEqual(budget.settle.call_count, 1)

    def test_stateless(self):
        model = Mock(return_value='{"refs":["M0"],"style":"plain","insight":"period"}')
        data = payload(rows=[{"category": "food", "period": 2, "band": 2}])
        result = service.analyze(data, model)
        self.assertEqual(result["version"], 4)
        with self.assertRaises(ValueError):
            service.analyze(data, model)
        model.return_value = ANSWER
        service.analyze(payload(), model)
        messages = model.call_args.args[0]
        self.assertEqual(len(messages), 2)
        self.assertNotIn("rows", messages[1]["content"])
        self.assertNotIn("request_id", messages[1]["content"])

    def test_deny_extra_fields(self):
        model = Mock()
        for data in [payload(user_id="owner"), payload(merchant="marker"), payload(topic="marker"),
                     payload(metrics=[{"id": "M0", "code": "current", "count": 3, "amount": 5, "note": "marker"}]),
                     payload(rows=[{"category": "food", "band": 1, "period": 8}]),
                     payload(type="brief", rows=[]), payload(type="query_intent", terms=["marker"], metrics=[])]:
            with self.assertRaises(ValueError):
                service.analyze(data, model)
        model.assert_not_called()

    def test_bad_output(self):
        for output in ['{"refs":["unknown"],"style":"plain"}', '{"amount":999}',
                       '{"style":"compare","refs":["M0"]}', 'not json']:
            with self.assertRaises(ValueError):
                service.analyze(payload(), lambda _: output)

    def test_query(self):
        result = service.analyze(payload(type="query_intent", terms=["贵", "对比"], metrics=[]),
                                 lambda _: '{"intent":"change"}')
        self.assertEqual(result["intent"], "change")

    def handler(self, tls=True, token="x"*40):
        handler = Mock()
        handler.path = service.PATH
        handler.connection = Mock(spec=ssl.SSLSocket) if tls else None
        handler.headers = Message()
        handler.headers["Content-Type"] = "application/json"
        handler.headers["Authorization"] = "Bearer " + token
        handler.headers["X-Zhizhang-Policy"] = POLICY
        body = json.dumps(payload()).encode()
        handler.headers["Content-Length"] = str(len(body))
        handler.rfile, handler.wfile = io.BytesIO(body), io.BytesIO()
        return handler

    @patch.dict(os.environ, ENV)
    @patch.object(service, "provider")
    def test_owner_tls_and_no_transcript(self, provider):
        for h in [self.handler(False), self.handler(token="y"*40)]:
            service.handle(h, None)
            h.send_response_only.assert_called_once_with(403)
            self.assertEqual(h.rfile.tell(), 0)
        provider.assert_not_called()
        provider.return_value = ANSWER
        h = self.handler()
        service.handle(h, lambda: CONFIG)
        h.send_response_only.assert_called_once_with(200)
        self.assertNotIn(b"33600", h.wfile.getvalue())
        provider.side_effect = RuntimeError("private-marker")
        h = self.handler()
        service.handle(h, lambda: CONFIG)
        h.send_response_only.assert_called_once_with(502)
        self.assertNotIn(b"private-marker", h.wfile.getvalue())

    @patch.dict(os.environ, ENV)
    @patch.object(service, "provider")
    def test_changed_policy_denied_before_reading_bill(self, provider):
        for field in ("ZHIZHANG_APPROVED_PROVIDER", "ZHIZHANG_APPROVED_MODEL",
                      "ZHIZHANG_RETENTION", "ZHIZHANG_VERIFIED"):
            with patch.dict(os.environ, {field: "changed"}):
                h = self.handler()
                service.handle(h, lambda: CONFIG)
                h.send_response_only.assert_called_once_with(403)
                self.assertEqual(h.rfile.tell(), 0)
        provider.assert_not_called()

    def test_grounded_explanations(self):
        first = payload()["metrics"][0]
        second = dict(first, id="M1", code="food", count=4, amount=10000)
        change = payload(intent="change", metrics=[dict(first, code="previous"), dict(second, code="current")])
        summary = payload(type="deep", intent="summary", topic="all", metrics=[first, second])
        for data, mode in [(summary, "share"), (change, "drivers")]:
            answer = dict(refs=["M0", "M1"], style="focus", insight=mode)
            self.assertEqual(service.analyze(data, lambda _: json.dumps(answer))["insight"], mode)
            for bad in [dict(answer, refs=["M0"]), dict(answer, refs=["M1","M0"]),
                        dict(answer, amount=0), dict(answer, insight="period")]:
                with self.assertRaises(ValueError):
                    service.analyze(dict(data, request_id=payload()["request_id"]),
                                    lambda _: json.dumps(bad))

    @patch.dict(os.environ, ENV)
    @patch.object(service, "provider", return_value=ANSWER)
    def test_dashboard_route_cannot_forward_to_chat(self, provider):
        # Loading the dashboard normally installs a process-wide DNS hook.
        with patch.object(socket, "getaddrinfo", socket.getaddrinfo):
            import serve
        with contextlib.ExitStack() as stack:
            hooks = [stack.enter_context(patch.object(serve, name)) for name in (
                "_chat_append", "_chat_save", "_bridge_chat", "_bridge_inject",
                "_bridge_append", "_remember_memory", "_recall_memory", "_notice_push",
                "_append_action_log", "_live_log_append", "_llm_chat", "call_plugin",
            )]
            stack.enter_context(patch.object(serve, "_llm_config", return_value=CONFIG))
            for tls, status in [(False, 403), (True, 200)]:
                h = self.handler(tls)
                serve.Handler.do_POST(h)
                h.send_response_only.assert_called_once_with(status)
                h._check_access.assert_not_called()
                h._chat_api.assert_not_called()
                h.log_message.assert_not_called()
            chat = Mock(path="/api/chat")
            chat._check_access.return_value = True
            serve.Handler.do_POST(chat)
            chat._chat_api.assert_called_once_with()
            ping = Mock(path="/api/ping")
            ping._check_access.return_value = True
            serve.Handler.do_GET(ping)
            self.assertEqual(ping._send.call_args.args[1]["service"], "console")
            for method in (serve.Handler.do_GET, serve.Handler.do_POST,
                           serve.Handler.do_PATCH, serve.Handler.do_DELETE):
                denied = Mock(path="/api/cron/jobs/test")
                denied._check_access.return_value = False
                method(denied)
                self.assertEqual(denied._send.call_args.args[0], 401)
            provider.assert_called_once()
            for hook in hooks:
                hook.assert_not_called()
