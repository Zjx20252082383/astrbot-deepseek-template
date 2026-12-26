"""Loopback only. Exercise the Dart client and both HTTPS hops without a model account."""
import contextlib
import io
import json
import os
import secrets
import shutil
import ssl
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from urllib.request import HTTPSHandler, ProxyHandler, build_opener

SRC = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(SRC / "front_end"))
import zhizhang_service as service


def dart_executable():
    dart = shutil.which("dart")
    if dart and dart.lower().endswith(".bat"):
        dart = str(Path(dart).parent / "cache/dart-sdk/bin/dart.exe")
    return dart if dart and Path(dart).is_file() else None


@unittest.skipUnless(dart_executable() and shutil.which("openssl"), "requires Dart and OpenSSL")
class LoopbackTests(unittest.TestCase):
    def test_private_channel(self):
        calls = []

        class SyntheticModel(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                calls.append((self.path, data))
                if len(data["messages"]) == 4:
                    query = {"type": "free"}
                else:
                    query = json.loads(data["messages"][1]["content"])
                answer = {"style": "plain", "refs": ["M0"], "insight": "pace"}
                if "rows" in query:
                    answer["insight"] = "band"
                if query.get("intent") == "summary":
                    answer.update(insight="share", refs=["M0", "M1"])
                if query["type"] == "consult":
                    answer = dict(action="review", focus="all", goal=None, limit=None,
                                  protect=[], method="auto", comment="每餐看着不贵，合起来再看。[food.sum]。")
                content = json.dumps(answer)
                if query["type"] == "free":
                    content = "购物和生活合计{{shopping+living}}元。\n这两块下月都还会发生吗？"
                finish = "stop"
                if query.get("format") == "dialogue":
                    content = json.dumps({"history": "private-marker"} if query["question"] == "结构异常"
                                         else {"parts": [{"stat": "remaining"},
                                                         {"text": "不用再比价。", "depends": [0]}],
                                               "history": "private-marker"})
                if query.get("format") == "guided":
                    if query["question"] == "还有什么办法":
                        content = "private-marker"
                    elif query["question"] == "怎样调整":
                        answer["comment"] = "每笔记下外卖实付价，下次对比选低价。[food.sum]。"
                        content = json.dumps(answer)
                    else:
                        finish = "length"
                result = {"choices": [{"finish_reason": finish, "message": {"content": content}}]}
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps(result).encode())

        with tempfile.TemporaryDirectory() as tmp, contextlib.ExitStack() as stack:
            cert, key = str(Path(tmp) / "test.pem"), str(Path(tmp) / "test.key")
            subprocess.run(["openssl", "req", "-config", os.devnull, "-x509", "-newkey", "rsa:2048", "-nodes",
                            "-keyout", key, "-out", cert, "-days", "1", "-subj", "/CN=localhost",
                            "-addext", "subjectAltName=IP:127.0.0.1"], check=True, capture_output=True)
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ctx.load_cert_chain(cert, key)
            model = stack.enter_context(ThreadingHTTPServer(("127.0.0.1", 0), SyntheticModel))
            model.socket = ctx.wrap_socket(model.socket, server_side=True)
            threading.Thread(target=model.serve_forever, daemon=True).start()
            stack.callback(model.shutdown)
            # Trust only this temporary certificate for the provider hop.
            https = HTTPSHandler(context=ssl.create_default_context(cafile=cert))
            stack.enter_context(patch.object(service, "build_opener",
                                             lambda *args: build_opener(ProxyHandler({}), https, *args)))
            base = f"https://127.0.0.1:{model.server_port}/v1"
            owner = secrets.token_urlsafe(32)
            stack.enter_context(patch.dict(os.environ, {
                "ZHIZHANG_VERIFIED": "1", "ZHIZHANG_OWNER_TOKEN": owner,
                "ZHIZHANG_APPROVED_PROVIDER": base, "ZHIZHANG_APPROVED_MODEL": "synthetic",
                "ZHIZHANG_RETENTION": "仅本机测试", "ZHIZHANG_TLS_CERT": cert,
                "ZHIZHANG_TLS_KEY": key, "ZHIZHANG_HOST": "127.0.0.1", "ZHIZHANG_PORT": "0",
            }))
            logs = io.StringIO()
            stack.enter_context(contextlib.redirect_stderr(logs))
            stack.enter_context(contextlib.redirect_stdout(logs))
            server = service.start_if_verified(lambda: (base, "test-key", "synthetic"),
                                               expression=lambda: "gentle", pairing=service.PhonePairing("07369421"))
            stack.callback(server.server_close)
            stack.callback(server.shutdown)
            probe = SRC / "clients/flutter_client/test/zhizhang/loopback_probe.dart"
            result = subprocess.run([dart_executable(), str(probe), cert, str(server.server_port),
                                     str(model.server_port)], timeout=30, capture_output=True,
                                    env={**os.environ, "NO_PROXY": "127.0.0.1", "no_proxy": "127.0.0.1"})
            self.assertEqual(result.returncode, 0, result.stderr.decode(errors="replace"))
            self.assertEqual(logs.getvalue(), "")
            self.assertEqual(len(calls), 11)
            for i, (path, data) in enumerate(calls):
                self.assertEqual(path, "/v1/chat/completions")
                self.assertEqual(data["model"], "synthetic")
                if i == 10:
                    self.assertEqual([m["role"] for m in data["messages"]], ["system", "user", "assistant", "user"])
                    self.assertEqual(data["messages"][-1]["content"], "可以，从 AA 聚餐聊起吧。")
                    self.assertNotIn("response_format", data)
                    self.assertNotIn("thinking", data)
                    self.assertNotIn("max_tokens", data)
                    self.assertNotIn("temperature", data)
                    self.assertNotIn(owner, str(data))
                    continue
                self.assertEqual([m["role"] for m in data["messages"]], ["system", "user"])
                query = json.loads(data["messages"][1]["content"])
                if i >= 4:
                    self.assertEqual(query["format"], "grounded" if i == 4 else "guided" if i < 8 else "dialogue")
                    self.assertEqual(data["max_tokens"], 650)
                    self.assertIn(service.EXPRESSION_CUES["gentle"], data["messages"][0]["content"])
                    self.assertNotIn("history", query)
                else:
                    self.assertEqual(data["max_tokens"], 300)
                self.assertEqual("rows" in query, i == 2)
                self.assertNotIn("request_id", query)
                self.assertNotIn("version", query)
                self.assertNotIn(owner, str(data))
                self.assertNotIn("private-marker", str(data))
