"""dsh-Go ↔ 小满 的记忆桥（MCP 版）。

跑法：
    python scripts\\dshgo_memory_mcp.py
    # 默认监听 0.0.0.0:6192，Streamable HTTP 端点是 http://<电脑IP>:6192/mcp

它不自己存东西，全部转给正在跑的 serve.py（127.0.0.1:6191）：
    POST /api/memory/ingest   写一条
    GET  /api/memory/recall   按关键词取
这样手机端和小满后端看到的是同一份 dshgo_memory.jsonl，不会各存一份。

dsh-Go 那边装 dsh-mcp-center（设置 → MCP Center → ＋ Add MCP server →
Streamable HTTP，URL 填 http://100.120.103.33:6192/mcp，认证 none）就能用。
"""
import json
import os
import urllib.parse
import urllib.request

from mcp.server.fastmcp import FastMCP

SERVER = os.environ.get("SHIHAI_BASE", "http://127.0.0.1:6191").rstrip("/")
TIMEOUT = float(os.environ.get("SHIHAI_TIMEOUT", "8"))

mcp = FastMCP("shihai-memory", host="0.0.0.0", port=int(os.environ.get("MCP_PORT", "6192")))


def _post(path: str, payload: dict) -> dict:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(SERVER + path, data=data, method="POST",
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _get(path: str, params: dict) -> dict:
    qs = urllib.parse.urlencode({k: v for k, v in params.items() if v not in (None, "")})
    url = SERVER + path + ("?" + qs if qs else "")
    with urllib.request.urlopen(url, timeout=TIMEOUT) as resp:
        return json.loads(resp.read().decode("utf-8"))


@mcp.tool()
def memory_ingest(text: str, role: str = "assistant") -> str:
    """把这段对话存进小满（识海）的记忆，两边共用一份。

    Args:
        text: 要记住的原话，一问一答各调一次，别把两个人的话揉成一段。
        role: "user" 是鑫鑫说的，"assistant" 是小满/你自己说的。
    """
    body = str(text or "").strip()
    if not body:
        return "没写东西，跳过。"
    try:
        rec = _post("/api/memory/ingest",
                    {"role": role, "text": body, "source": "dshgo"})
    except Exception as exc:  # noqa: BLE001
        return f"没送进去：{exc}（先确认电脑上的 serve.py 开着、6191 通）"
    if rec.get("status") != "ok":
        return f"没存成：{rec.get('message') or rec}"
    return f"存好了，现在共 {rec.get('count', '?')} 条。"


@mcp.tool()
def memory_recall(query: str = "", limit: int = 10, hours: float = 0.0) -> str:
    """取小满这边记得的事：按关键词捞，空关键词就是最近几条。

    Args:
        query: 关键词，空格分隔多个，命中任一即可；留空取最近的。
        limit: 最多几条，1–50。
        hours: 只看最近这么多小时，0 表示不限。
    """
    try:
        lim = max(1, min(50, int(limit or 10)))
        data = _get("/api/memory/recall",
                    {"q": query, "limit": lim, "hours": hours or ""})
    except Exception as exc:  # noqa: BLE001
        return f"取不到：{exc}（先确认 serve.py 开着、6191 通）"
    rows = data.get("items") or []
    if not rows:
        return "这边没有相关的记忆。"
    lines = []
    for r in rows:
        import time as _t
        stamp = _t.strftime("%m-%d %H:%M", _t.localtime(float(r.get("ts") or 0)))
        who = "鑫鑫" if r.get("role") == "user" else "小满"
        lines.append(f"[{stamp}] {who}：{str(r.get('text') or '')[:300]}")
    return "\n".join(lines)


if __name__ == "__main__":
    mcp.run(transport="streamable-http")
