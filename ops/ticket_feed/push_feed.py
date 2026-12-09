#!/usr/bin/env python3
"""把本地 JSON 推到 astrbot-deepseek-template 的 ticket-feed 分支。

用法：
    python3 ~/shihai_feed/push_feed.py <本地json路径> [远端相对路径]
默认远端路径 ops/ticket_feed/flight_inbox.json。
token 从 ~/.config/shihai/gh_token 读取（不打印）。
"""
import base64
import json
import os
import sys
import urllib.error
import urllib.request

OWNER = "Zjx20252082383"
REPO = "astrbot-deepseek-template"
BRANCH = "ticket-feed"
API = f"https://api.github.com/repos/{OWNER}/{REPO}/contents"


def token() -> str:
    p = os.path.expanduser("~/.config/shihai/gh_token")
    with open(p, "r", encoding="utf-8") as f:
        return f.read().strip()


def req(url: str, tok: str, method: str = "GET", payload=None):
    data = json.dumps(payload).encode() if payload is not None else None
    r = urllib.request.Request(url, data=data, method=method)
    r.add_header("Authorization", f"Bearer {tok}")
    r.add_header("Accept", "application/vnd.github+json")
    if data:
        r.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(r, timeout=25) as resp:
        return json.loads(resp.read().decode())


def get_sha(tok: str, path: str):
    try:
        d = req(f"{API}/{path}?ref={BRANCH}", tok)
        return d.get("sha")
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise


def push(local_path: str, remote_path: str, message: str) -> str:
    tok = token()
    with open(local_path, "rb") as f:
        raw = f.read()
    # JSON 文件先本地校验合法性
    if local_path.endswith(".json"):
        json.loads(raw.decode("utf-8"))
    sha = get_sha(tok, remote_path)
    payload = {
        "message": message,
        "content": base64.b64encode(raw).decode(),
        "branch": BRANCH,
    }
    if sha:
        payload["sha"] = sha
    d = req(f"{API}/{remote_path}", tok, "PUT", payload)
    return d["commit"]["sha"][:8]


if __name__ == "__main__":
    local = sys.argv[1]
    remote = sys.argv[2] if len(sys.argv) > 2 else "ops/ticket_feed/flight_inbox.json"
    msg = sys.argv[3] if len(sys.argv) > 3 else "feed: 更新机票报价"
    try:
        print("PUSH_OK", remote, push(local, remote, msg))
    except Exception as e:
        print("PUSH_FAIL", remote, type(e).__name__, str(e)[:300])
        sys.exit(1)
