"""QQ 重连后的补偿性主动开口（2026-12-09 鑫鑫提的）。

场景：协议端（SnowLuma）掉线时，AstrBot 这边还活着，写出去的每条消息都撞
`aiocqhttp.exceptions.ApiNotAvailable`——她没有"死"，只是发不出话。协议端
回来以后，如果她已经 **12 小时以上** 没出过声，这里让她结合"断了多久、现在
几点、断开前最后在聊什么"主动说一句，而不是等下一轮念头阈值自然轮到。

三道闸，缺一不可：
1. 真的断过：探测从"不通"变"通"才算重连；进程冷启动的第一次探测只登记，不判；
2. 断够久：距上次出话 ≥ GAP_HOURS（取自 will.budget 的 since_last_speak）；
3. 别扰人：夜间不开口；同一次重连只开一次口，且两次之间至少隔 COOLDOWN。

本模块只做确定性判断与文案拼装，不调用第二个模型——真正的生成走
main._generate 那条主动出口，风格、语气、记忆都在原有链路里。
"""

from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any, Dict, Optional, Sequence

# 断多久算"太久没说话"：12 小时是鑫鑫 2026-12-09 给的口径
GAP_HOURS = 12.0
# 探针节流：一分钟看一次连接状态，够用且不吵
PROBE_EVERY = 60.0
# 两次重连开口之间的最小间隔：防止协议端反复抖动，一句话被说成三遍
COOLDOWN = 6 * 3600.0
# 夜间免打扰（与 behavior/tasks.py 的 quiet_hours 同口径：23 点到次日 7 点）
QUIET_START = 23
QUIET_END = 7

STATE_FILE = "reconnect_state.json"


def _now_hm(ts: float) -> str:
    return time.strftime("%H:%M", time.localtime(ts))


def _weekday(ts: float) -> str:
    return ("周一", "周二", "周三", "周四", "周五", "周六", "周日")[
        time.localtime(ts).tm_wday]


def in_quiet(ts: Optional[float] = None) -> bool:
    """夜间免打扰：23:00–07:00 不主动开口。"""
    hour = time.localtime(float(ts if ts is not None else time.time())).tm_hour
    if QUIET_START <= QUIET_END:
        return QUIET_START <= hour < QUIET_END
    return hour >= QUIET_START or hour < QUIET_END


def load(path: Optional[Path]) -> Dict[str, Any]:
    if not path or not Path(path).exists():
        return {}
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:  # noqa: BLE001 - 状态文件坏了按"没记录"处理
        return {}


def save(path: Optional[Path], data: Dict[str, Any]) -> None:
    if not path:
        return
    try:
        p = Path(path)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1),
                       encoding="utf-8")
        import os as _os
        _os.replace(tmp, p)
    except Exception:  # noqa: BLE001 - 落盘失败不能拖垮心跳
        pass


def qq_up(client: Any) -> Optional[bool]:
    """协议端此刻通不通：True 通 / False 断 / None 判不了。

    直接看 aiocqhttp 反向 WS 的连接登记表，不发任何 API 请求——断线时
    `call_action` 会抛 ApiNotAvailable，拿它当探针等于每次心跳都往墙上撞一次。

    登记表可能藏在三层不同的对象上，取决于调用方拿到的是哪一个：
      · `CQHttp._wsr_api_clients`            —— 适配器本体（dict）
      · `UnifiedApi._wsr_api._api_clients`  —— CQHttp.api（本插件 platform_client
        取到的就是它，`bot.api` 返回 self._api）
      · `WebSocketReverseApi._api_clients`  —— 直接拿到 wsr api 的情况
    判不了（属性都不在、适配器换代）时返回 None，调用方按"不开口"处理：
    宁可这次不说，也不要在错误的状态下说。
    """
    if client is None:
        return None
    candidates = []
    candidates.append(getattr(client, "_wsr_api_clients", None))
    candidates.append(getattr(client, "_api_clients", None))
    for holder in (client, getattr(client, "_api", None)):
        if holder is None:
            continue
        wsr = getattr(holder, "_wsr_api", None)
        if wsr is not None:
            candidates.append(getattr(wsr, "_api_clients", None))
    for conns in candidates:
        if isinstance(conns, dict):
            return bool(conns)
    return None


def build_task(gap_sec: float, now_ts: float,
               recent: Sequence[Dict[str, Any]] = ()) -> str:
    """给 _generate 加的那段"这次为什么开口"。

    只描述情境，不做情绪指定——情绪由意图包里的「此刻情绪」给。
    明确排除三类她最容易犯的开场：解释技术原因、道歉腔、确认对方还在。
    """
    gap_h = max(0.0, float(gap_sec)) / 3600.0
    # 账本读不出来时调用方会给 1e9 秒（≈31 年）当"很久"，这种数字不能写进情境
    gap_desc = "很久" if gap_h >= 720 else f"大约 {gap_h:.1f} 小时"
    lines = [
        "\n【这次开口的来由：QQ 刚重新连上】",
        f"你这边断了{gap_desc}。这段时间你说不出话，"
        f"他也没收到你的消息。现在是 {_now_hm(now_ts)}（{_weekday(now_ts)}）。",
    ]
    tail = []
    for r in list(recent)[-4:]:
        who = "你" if str(r.get("role", "")) == "assistant" else "他"
        body = str(r.get("content", "") or "").replace("\n", " ").strip()
        if body:
            tail.append(f"{who}：{body[:50]}")
    if tail:
        lines.append("断开前你们最后说到：\n" + "\n".join("- " + t for t in tail))
    else:
        lines.append("断开前没留下最近的话。")
    lines.append(
        "现在直接说一句你此刻想对鑫鑫说的话，把这段空档接上："
        "可以从你手上正在做的一件小事说起，也可以提一句这么久没声音；"
        "不要解释技术原因，不要说「重新连接」「断线」「系统」这类词，"
        "不要用道歉腔开场，不要问「你还在吗」「还记得我吗」。"
        "一两句话，像刚回过神来开口。")
    return "\n".join(lines)


_SNOWLUMA_FILE_RE = re.compile(r"snowluma-(\d{4})-(\d{2})-(\d{2})\.log$")
_HMS_RE = re.compile(r"(\d{2}):(\d{2}):(\d{2})")
# 事件超过这么久没更新，就当日志没在写，别拿陈旧状态判现在的连接
RECV_STATE_MAX_AGE = 24 * 3600.0


def snowluma_recv_state(log_dir: Any, now_ts: Optional[float] = None) -> Optional[bool]:
    """SnowLuma 收信健康：True 正常 / False 哑了 / None 无记录。

    为什么单看反向 WS 不够：2026-12-10 晚 QQ 客户端的收信路径从 13:17 起
    哑了 87 分钟，而进程、端口、反向 WS 全都 Established——探针永远等不到
    「不通→通」的翻转，重连开口一次也不会触发。运行日志里的
    `[Hook] receive path stale ... reporting good=false` 与
    `receive path recovered` 是进程之外唯一能反映收信真实状态的信号，
    纯文件读取，不需要 HTTP 口令（那条路 7 种写法全是 401）。
    """
    if not log_dir:
        return None
    try:
        d = Path(log_dir)
        if not d.is_dir():
            return None
        files = sorted(
            [p for p in d.iterdir() if _SNOWLUMA_FILE_RE.search(p.name)],
            reverse=True)[:3]
    except Exception:  # noqa: BLE001 - 读不到就当判不了
        return None
    latest_ts = None
    latest_up = None
    for p in files:
        m = _SNOWLUMA_FILE_RE.search(p.name)
        if not m:
            continue
        try:
            base = time.mktime((int(m.group(1)), int(m.group(2)),
                                int(m.group(3)), 0, 0, 0, 0, 0, -1))
        except Exception:  # noqa: BLE001
            continue
        try:
            raw = p.read_text(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            continue
        # 只看尾部：一天能写到几十 KB，没必要全文扫
        for line in raw[-8000:].splitlines():
            low = line.lower()
            if "receive path stale" in low:
                ev = False
            elif ("receive path recovered" in low
                  or "login detected" in low
                  or "receive health armed" in low):
                ev = True
            else:
                continue
            ts = base
            hm = _HMS_RE.search(line)
            if hm:
                try:
                    ts = base + int(hm.group(1)) * 3600 + \
                        int(hm.group(2)) * 60 + int(hm.group(3))
                except Exception:  # noqa: BLE001
                    ts = base
            if latest_ts is None or ts >= latest_ts:
                latest_ts, latest_up = ts, ev
    if latest_ts is None:
        return None
    if now_ts and (float(now_ts) - latest_ts) > RECV_STATE_MAX_AGE:
        return None
    return latest_up


def link_state(client: Any, log_dir: Any = None) -> Optional[bool]:
    """综合判据：反向 WS 通 + SnowLuma 收信健康，两条都通才算通。"""
    ws = qq_up(client)
    if ws is False:
        return False
    if ws is None:
        return None
    recv = snowluma_recv_state(log_dir)
    if recv is False:
        return False
    return True
