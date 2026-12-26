"""手机动作的真相层：她说「闹钟定好了」就必须真有手机回执。

为什么要有这一层：
`phone_control` 都没调（日志里那两天零条 set_alarm），第二天自然什么响都没有。
光靠提示词约束不住，所以在出口上加一次核对：

1. 回复里出现「闹钟/闹铃 + 定好/设好/写了」这类**完成体**说法；
2. 查 `shihai_phone/actions.jsonl` 里近 30 分钟有没有成功的 set_alarm；
3. 没有 → 先从回复里把时间抠出来（七点 / 7:30 / 七点半 / 下午三点），
4. 待补队列由心跳循环每秒级重试，手机一回来就补上，并主动告诉他一声。

不做的事：不改她的语气、不代替她说话，只在「没做成却说做成了」这一处兜底。
"""

from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

BASE = "http://127.0.0.1:6191"
RECENT_OK_WINDOW = 1800.0      # 半小时内成功的 set_alarm 就算「真的定了」
PENDING_TTL = 86400.0          # 待补的闹钟最多留一天，过期作废

# 完成体：说了就等于宣布「已经落账」
_DONE = ("定好", "订好", "设好", "调好", "定了", "设了", "调了", "定上", "设上",
         "写好", "写上", "写了", "留好", "留了", "留一句", "留句话", "上好了",
         "已定", "已设", "搞定", "安排好了", "安排上")
# 只算「跟她闹钟有关」的物件
_ALARM = ("闹钟", "闹铃", "闹钟名", "闹钟里", "闹铃名")
_NOTE = ("留言", "留句话", "写了句话", "写一句", "写了句")
_SENT_SPLIT = re.compile(r"[。！？!?；;\n]")

_CN_DIGIT = {"零": 0, "〇": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
             "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}


# ---------------------------------------------------------------- 账本

def data_dir() -> Path:
    try:
        from astrbot.core.utils.astrbot_path import get_astrbot_plugin_data_path
        d = Path(get_astrbot_plugin_data_path()) / "shihai_phone"
    except Exception:  # noqa: BLE001 - 取不到就退到仓库内相对路径，别让守卫整条失效
        d = Path("data/plugin_data/shihai_phone")
    d.mkdir(parents=True, exist_ok=True)
    return d


def ledger_path() -> Path:
    return data_dir() / "actions.jsonl"


def pending_path() -> Path:
    return data_dir() / "pending_alarms.json"


def record(entry: Dict[str, Any]) -> None:
    entry = dict(entry)
    entry.setdefault("ts", time.time())
    try:
        with ledger_path().open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except Exception:  # noqa: BLE001
        pass


def _tail(n: int = 200) -> List[Dict[str, Any]]:
    p = ledger_path()
    if not p.exists():
        return []
    try:
        lines = p.read_text(encoding="utf-8").splitlines()[-n:]
    except Exception:  # noqa: BLE001
        return []
    out = []
    for line in lines:
        try:
            out.append(json.loads(line))
        except Exception:  # noqa: BLE001
            continue
    return out


def recent_ok(within: float = RECENT_OK_WINDOW) -> bool:
    now = time.time()
    for e in reversed(_tail()):
        if now - float(e.get("ts") or 0) > within:
            break
        if e.get("action") == "set_alarm" and e.get("ok") and not e.get("dry"):
            return True
    return False


def last_alarm() -> Optional[Dict[str, Any]]:
    for e in reversed(_tail()):
        if e.get("action") == "set_alarm":
            return e
    return None


# ---------------------------------------------------------------- 时间解析

def _cn_num(s: str) -> Optional[int]:
    s = (s or "").strip()
    if not s:
        return None
    if s.isdigit():
        return int(s)
    if s == "十":
        return 10
    if s.startswith("十"):
        rest = _cn_num(s[1:])
        return 10 + (rest or 0) if rest is not None else None
    if "十" in s:
        head, _, tail = s.partition("十")
        h = _CN_DIGIT.get(head, 1 if head == "" else None)
        if h is None:
            return None
        t = _CN_DIGIT.get(tail, 0) if tail else 0
        return h * 10 + t
    if len(s) == 1:
        return _CN_DIGIT.get(s)
    return None


_NUM = r"[0-9零〇一二三四五六七八九十两]{1,3}"
_HM = re.compile(r"(\d{1,2})\s*[:：]\s*(\d{2})")
_HOUR_MIN = re.compile(rf"({_NUM})\s*点\s*(半|{_NUM}\s*分?)?")
_PERIOD = ("凌晨", "清晨", "早上", "早", "上午", "中午", "下午", "傍晚", "晚上", "夜里", "明早", "今晚")


def parse_clock(text: str) -> Optional[Tuple[int, int]]:
    """从一句话里抠出「几点几分」；抠不到返回 None。
"""
    t = text or ""
    m = _HM.search(t)
    if m:
        h, mi = int(m.group(1)), int(m.group(2))
        h = _fix_period(t, m.start(), h)
        if 0 <= h <= 23 and 0 <= mi <= 59:
            return h, mi
    m = _HOUR_MIN.search(t)
    if not m:
        return None
    h = _cn_num(m.group(1))
    if h is None:
        return None
    mi = 0
    tail = (m.group(2) or "").strip()
    if tail == "半":
        mi = 30
    elif tail:
        v = _cn_num(re.sub(r"\s*分$", "", tail))
        if v is not None and 0 <= v <= 59:
            mi = v
    h = _fix_period(t, m.start(), h)
    if not (0 <= h <= 23):
        return None
    return h, mi


def _fix_period(text: str, idx: int, hour: int) -> int:
    head = text[max(0, idx - 6): idx]
    if any(w in head for w in ("下午", "傍晚", "晚上", "夜里", "今晚")) and hour < 12:
        return hour + 12
    if "中午" in head and hour < 11:
        return hour + 12
    if "凌晨" in head and hour == 12:
        return 0
    return hour


# ---------------------------------------------------------------- 声称识别

def find_claim(text: str) -> Optional[Dict[str, Any]]:
    """回复里有没有「把闹钟说成已经做完」的句子；有就把时间和原句带出来。
"""
    if not text:
        return None
    for raw in _SENT_SPLIT.split(text):
        s = raw.strip()
        if not s:
            continue
        alarmish = any(w in s for w in _ALARM) or (
            any(w in s for w in _NOTE) and any(w in s for w in ("闹钟", "手机", "铃声")))
        if not alarmish:
            continue
        if not any(w in s for w in _DONE):
            continue
        clock = parse_clock(s)
        return {
            "kind": "alarm",
            "sentence": s,
            "hour": clock[0] if clock else None,
            "minute": clock[1] if clock else None,
            "label": _guess_label(s),
        }
    return None


def _guess_label(text: str) -> str:
    for pa in (r"[「“\"]([^」”\"]{1,14})[」”\"]",):
        m = re.search(pa, text)
        if m:
            return m.group(1).strip()
    return "起床啦，小满叫的"


# ---------------------------------------------------------------- 执行

def post_action(action: str, args: Dict[str, Any], wait: float = 8.0) -> Dict[str, Any]:
    body = json.dumps({"action": action, "args": args,
                       "note": "闹钟真相守卫", "wait": wait},
                      ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        BASE + "/api/phone/action", data=body,
        headers={"Content-Type": "application/json; charset=utf-8"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=max(6.0, wait + 8.0)) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.URLError as e:
        return {"status": "offline", "message": f"连不上电脑上的指令队列（{e.reason}）"}
    except Exception as e:  # noqa: BLE001
        return {"status": "error", "message": f"{type(e).__name__}: {e}"}


def _label_of(claim: Dict[str, Any]) -> str:
    return str(claim.get("label") or "起床啦，小满叫的")[:30]


def ensure(claim: Dict[str, Any], wait: float = 8.0) -> Tuple[bool, str]:
    """确保这条闹钟真的存在：没有就真下一个；返回 (成没成, 说明)。
"""
    if recent_ok():
        return True, "近半小时内有成功回执"
    hour = claim.get("hour")
    minute = claim.get("minute")
    if hour is None:
        # 说定了却没给时间：宁可让她知道没落地，也不猜一个时间乱定
        return False, "她说了定闹钟，但回复里没写几点"
    res = post_action("set_alarm", {"hour": int(hour), "minute": int(minute or 0),
                                    "label": _label_of(claim), "skip_ui": True}, wait=wait)
    ok = res.get("status") == "ok"
    detail = str(res.get("detail") or res.get("message") or res.get("status") or "")
    record({"action": "set_alarm", "ok": ok,
            "args": {"hour": int(hour), "minute": int(minute or 0), "label": _label_of(claim)},
            "detail": detail[:200], "from": "claim_guard"})
    if not ok:
        queue_pending(claim)
    return ok, detail


def defuse(text: str, detail: str) -> str:
    """没定成就把话改回实话：保留原来的语气，只在后面补一句实情。
"""
    why = (detail or "").strip()
    if "没来取" in why or "offline" in why or "连不上" in why:
        note = "——不过手机这会儿没连上，闹钟其实还没定成，等它回来我立刻补上。"
    elif "没写几点" in why:
        note = "——不过我没说清几点，闹钟还没真定上，你说个时间我就去定。"
    else:
        note = f"——不过这条没落地（{why[:30] or '不知道为啥'}），我得再试一次。"
    body = (text or "").rstrip()
    return body + "\n" + note


# ---------------------------------------------------------------- 待补队列

def queue_pending(claim: Dict[str, Any]) -> None:
    items = pending()
    items = [i for i in items if time.time() - float(i.get("ts") or 0) < PENDING_TTL]
    for i in items:
        if i.get("hour") == claim.get("hour") and i.get("minute") == claim.get("minute"):
            return
    items.append({"hour": claim.get("hour"), "minute": claim.get("minute"),
                  "label": _label_of(claim), "ts": time.time(), "tries": 0})
    _save_pending(items)


def pending() -> List[Dict[str, Any]]:
    p = pending_path()
    if not p.exists():
        return []
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception:  # noqa: BLE001
        return []


def _save_pending(items: List[Dict[str, Any]]) -> None:
    try:
        pending_path().write_text(json.dumps(items, ensure_ascii=False, indent=1),
                                  encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass


def retry_pending() -> List[Dict[str, Any]]:
    """心跳里调：手机回来后把欠的闹钟补上，返回补成功的条目。
"""
    items = pending()
    if not items:
        return []
    alive = [i for i in items if time.time() - float(i.get("ts") or 0) < PENDING_TTL]
    done: List[Dict[str, Any]] = []
    rest: List[Dict[str, Any]] = []
    for i in alive:
        if i.get("hour") is None:
            continue                      # 没时间的条目补不了，等她自己重说
        res = post_action("set_alarm", {"hour": int(i["hour"]),
                                        "minute": int(i.get("minute") or 0),
                                        "label": str(i.get("label") or "起床啦，小满叫的")[:30],
                                        "skip_ui": True}, wait=6.0)
        if res.get("status") == "ok":
            record({"action": "set_alarm", "ok": True, "args": i,
                    "detail": str(res.get("detail") or "补上了")[:200], "from": "retry"})
            done.append(i)
        else:
            i["tries"] = int(i.get("tries") or 0) + 1
            if i["tries"] <= 200:
                rest.append(i)
    _save_pending(rest)
    return done
