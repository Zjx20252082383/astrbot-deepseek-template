"""识海 lite 观测台：只读插件数据目录，把心智状态画出来。

零第三方依赖（仅 Python 标准库），零写入——页面看到的一切都来自插件自己落的盘：
    dashboard.json   快照 + 情绪历史（main.py 心跳每分钟写一次）
    shihai_graph.json 记忆图谱（节点/边）
    tasks.json       提醒与待办

用法（在插件目录或任意位置）：
    python observer.py                       # 自动找默认数据目录，端口 6188
    python observer.py --port 6201 --root "路径"
默认数据目录 = 脚本所在目录的上两级 / plugin_data / astrbot_plugin_shihai_demo
（插件装在 AstrBot/data/plugins/<name>，数据在 AstrBot/data/plugin_data/<name>）。
自动定位失败时用 --root 明确指定，例如：
    python observer.py --root "qqbot_runtime/data/plugin_data/astrbot_plugin_shihai_demo"

只绑定 127.0.0.1；数据里有记忆原文，不要把端口开到公网。
"""

from __future__ import annotations

import argparse
import json
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

PLUGIN_NAME = "astrbot_plugin_shihai_demo"
HERE = Path(__file__).resolve().parent
_KEY_RX = re.compile(r"^[0-9a-f]{1,24}$")


def default_root() -> Path:
    # …/data/plugins/<plugin> → …/data/plugin_data/<plugin>
    data_dir = HERE.parent.parent
    return data_dir / "plugin_data" / PLUGIN_NAME


def read_json(path: Path):
    try:
        with open(path, "r", encoding="utf-8-sig") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def users_payload(root: Path):
    rows = []
    if root.is_dir():
        for child in sorted(root.iterdir()):
            dash = read_json(child / "dashboard.json")
            state = read_json(child / "mind_state.json")
            snap = (dash or {}).get("snapshot") or state or {}
            if not snap:
                continue
            rows.append({
                "id": child.name,
                "updated_at": snap.get("updated_at", 0),
                "nodes": ((snap.get("graph") or {}).get("nodes", 0)),
                "urge": snap.get("urge", 0),
            })
    rows.sort(key=lambda r: -float(r.get("updated_at") or 0))
    return {"users": rows, "root": str(root)}


class Handler(BaseHTTPRequestHandler):
    server_version = "ShihaiObserver/0.3"
    root = default_root()

    def _send(self, code: int, body: bytes, ctype: str):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, payload, code: int = 200):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._send(code, body, "application/json; charset=utf-8")

    def do_GET(self):
        parsed = urlparse(self.path)
        path, qs = parsed.path, parse_qs(parsed.query)
        if path in ("/", "/index.html"):
            try:
                body = (HERE / "observer.html").read_bytes()
            except OSError:
                return self._send(500, "observer.html 缺失".encode("utf-8"),
                                  "text/plain; charset=utf-8")
            return self._send(200, body, "text/html; charset=utf-8")
        if path == "/api/users":
            return self._json(users_payload(self.root))
        u = (qs.get("u", [""])[0] or "").strip()
        if not _KEY_RX.match(u):
            return self._json({"error": "bad user"}, 400)
        folder = self.root / u
        if path == "/api/state":
            dash = read_json(folder / "dashboard.json")
            if dash:
                return self._json(dash)
            state = read_json(folder / "mind_state.json")
            return self._json({"snapshot": state, "history": []})
        if path == "/api/graph":
            graph = read_json(folder / "shihai_graph.json") or {"nodes": {}, "edges": []}
            return self._json(graph)
        if path == "/api/tasks":
            data = read_json(folder / "tasks.json")
            return self._json({"tasks": data if isinstance(data, list) else []})
        return self._json({"error": "not found"}, 404)

    def log_message(self, fmt, *args):  # 静默访问日志
        pass


def main():
    ap = argparse.ArgumentParser(description="识海 lite 观测台（只读）")
    ap.add_argument("--port", type=int, default=6188)
    ap.add_argument("--root", default="", help="插件数据目录（…/plugin_data/astrbot_plugin_shihai_demo）")
    args = ap.parse_args()

    root = Path(args.root).resolve() if args.root else default_root()
    Handler.root = root
    users = users_payload(root)["users"]
    print(f"[观测台] 数据目录：{root}")
    if not users:
        print("[观测台] 还没有用户数据——先在面板里聊一句，或者用 --root 指向正确目录。")
    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    print(f"[观测台] 打开 http://127.0.0.1:{args.port}  （Ctrl+C 退出）")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
