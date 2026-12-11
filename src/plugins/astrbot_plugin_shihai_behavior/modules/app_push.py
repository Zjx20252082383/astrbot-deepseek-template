# -*- coding: utf-8 -*-
"""把定时汇报推到手机弹窗（不再只走 QQ 私聊）。

背景：晨间简报、抖音评论巡逻汇报、刷视频分享原来都是 self.sender.send 发到
QQ 私聊，手机上得开 QQ 才看得见。现在手机端有悬浮球（FloatingService）每 20
秒轮询 /api/notice，所以同一段文字可以走 serve.py 的内存队列：
    POST http://127.0.0.1:6191/api/notice  {title, body, expr}
手机侧会发系统通知 + 在球旁弹卡片。

另外顺手写一份 App 聊天记录（front_end/chat_history.json，与 serve.py 的
CHAT_FILE 同一个文件、同一套结构），这样聊天页里也留得下这条汇报。

推送失败（serve 没起 / 端口不通）时由调用方决定要不要退回 QQ，本模块只管
"推没推成功"，不做兜底策略。
"""

from __future__ import annotations
try:
    from .._paths import REPO
except ImportError:  # 直接以 modules 为顶层包运行（CLI/自测）
    from _paths import REPO

import json
import os
import time
import urllib.error
import urllib.request
from pathlib import Path

PROJ = REPO
APP_CHAT_FILE = REPO / "src" / "front_end" / "chat_history.json"
NOTICE_URL = os.environ.get("SHIHAI_NOTICE_URL", "http://127.0.0.1:6191/api/notice")

# 2026-12-09：最近一次汇报实际走了哪条通道（"app"=手机弹窗，"qq"=QQ 兜底）。
# 原来 report() 只回 bool，"已发" 到底是发到手机还是 QQ 看不出来，QQ 断了也没人知道。
LAST_CHANNEL = ""


def _post_notice(title: str, body: str, expr: str = "") -> bool:
    data = json.dumps(
        {"title": title[:40], "body": body[:2000], "expr": expr[:30]},
        ensure_ascii=False,
    ).encode("utf-8")
    req = urllib.request.Request(
        NOTICE_URL, data=data, method="POST",
        headers={"Content-Type": "application/json; charset=utf-8"},
    )
    try:
        with urllib.request.urlopen(req, timeout=4) as resp:
            payload = json.loads(resp.read().decode("utf-8") or "{}")
        return str(payload.get("status") or "") == "ok"
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError):
        return False


async def push_notice(title: str, body: str, expr: str = "") -> bool:
    """异步推一条弹窗。返回是否真的入队成功。"""
    import asyncio

    return await asyncio.to_thread(_post_notice, title, body, expr)


def append_app_chat(item: dict, limit: int = 400) -> None:
    """往 App 聊天记录里追加一条（结构与 serve.py 的 _chat_save 完全一致）。

    只写 assistant 角色的汇报；失败就放弃，不能因为写记录把定时任务搞挂。
    """
    row = {"role": str(item.get("role") or "assistant"),
           "text": str(item.get("text") or ""),
           "ts": float(item.get("ts") or time.time())}
    for key in ("expr", "via", "kind"):
        if item.get(key):
            row[key] = str(item[key])
    today = time.strftime("%Y-%m-%d")
    try:
        data = json.loads(APP_CHAT_FILE.read_text(encoding="utf-8-sig"))
        if not isinstance(data, dict):
            data = {}
    except Exception:  # noqa: BLE001 - 首次没有文件
        data = {}
    items = data.get("items")
    if not isinstance(items, list):
        items = []
    data["date"] = today
    items.append(row)
    data["items"] = items[-limit:]
    try:
        APP_CHAT_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = APP_CHAT_FILE.with_name(APP_CHAT_FILE.name + ".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        tmp.replace(APP_CHAT_FILE)
    except Exception:  # noqa: BLE001 - 写不进去不影响推送
        pass


async def report(title: str, body: str, *, expr: str = "",
                 fallback=None, append: bool = True,
                 both: bool = False) -> bool:
    """汇报的标准出口：先推弹窗 + 记 App 聊天，再按 fallback 决定要不要走 QQ。

    fallback 给的是一个 awaitable callable，比如
        lambda: self.sender.send(body, single=True)
    append=False 用在调用方自己已经写过 App 聊天记录（比如抖音巡逻的
    _write_app_chat）的场合，免得同一段文本在聊天页里出现两遍。
    both=True 是 2026-12-11 加的晨间简报专用口径：手机弹窗和 QQ 私聊都要发，
    不再"推得动就不走 QQ"。App 聊天记录仍然只写一次，不重复记账。
    """
    if append:
        append_app_chat({"role": "assistant", "text": body, "expr": expr,
                         "via": "app", "kind": "report"})
    global LAST_CHANNEL
    app_ok = await push_notice(title, body, expr)
    qq_ok = False
    if fallback is not None and (both or not app_ok):
        try:
            qq_ok = bool(await fallback())
        except Exception:  # noqa: BLE001 - 兜底失败也不再抛
            qq_ok = False
    if app_ok and qq_ok:
        LAST_CHANNEL = "app+qq"
    elif app_ok:
        LAST_CHANNEL = "app"
    elif qq_ok:
        LAST_CHANNEL = "qq"
    else:
        LAST_CHANNEL = ""
    return app_ok or qq_ok
