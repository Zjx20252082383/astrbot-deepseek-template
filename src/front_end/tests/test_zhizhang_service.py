import io
import json
import os
import secrets
import ssl
import sys
import unittest
from email.message import Message
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import zhizhang_service as service


def payload(**changes):
    return dict({"request_id": secrets.token_urlsafe(16) + "==", "type": "follow_up",
                 "month": "2026-12", "version": 4, "platform": "combined", "basis": "daily",
                 "voice": "friendly", "intent": "amount", "topic": "外卖",
                 "metrics": [{"id": "M0", "code": "current", "amount": 33600, "count": 14}]},
                **changes)


class AnalysisTests(unittest.TestCase):
    def test_stateless(self):
        model = Mock(return_value='{"refs":["M0"],"style":"plain"}')
        data = payload(rows=[{"category": "food", "period": 2, "band": 2}])
        result = service.analyze(data, model)
        self.assertEqual(result["version"], 4)
        with self.assertRaises(ValueError):
            service.analyze(data, model)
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
        body = json.dumps(payload()).encode()
        handler.headers["Content-Length"] = str(len(body))
        handler.rfile, handler.wfile = io.BytesIO(body), io.BytesIO()
        return handler

    @patch.dict(os.environ, {"ZHIZHANG_VERIFIED": "1", "ZHIZHANG_OWNER_TOKEN": "x"*40})
    @patch.object(service, "provider")
    def test_owner_tls_and_no_transcript(self, provider):
        for h in [self.handler(False), self.handler(token="y"*40)]:
            service.handle(h, None)
            h.send_response_only.assert_called_once_with(403)
            self.assertEqual(h.rfile.tell(), 0)
        provider.assert_not_called()
        provider.return_value = '{"refs":["M0"],"style":"plain"}'
        h = self.handler()
        service.handle(h, None)
        h.send_response_only.assert_called_once_with(200)
        self.assertNotIn(b"33600", h.wfile.getvalue())
        provider.side_effect = RuntimeError("private-marker")
        h = self.handler()
        service.handle(h, None)
        h.send_response_only.assert_called_once_with(502)
        self.assertNotIn(b"private-marker", h.wfile.getvalue())
