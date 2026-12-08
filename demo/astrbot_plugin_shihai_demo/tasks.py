"""提醒与待办的最小集（识海 lite 三特性之一）。

覆盖日常那几句，不追求完备：
    "提醒我明天下午三点开会"      → 到点主动发提醒
    "半小时后提醒我拿快递"        → 相对时间
    "记得今晚八点叫我吃药"        → 触发词在前、时间在后也能解析
    粘贴一段带取件码/单号的快递短信 → 记一条无固定时间的待办

解析只用正则 + 本地时间，零依赖、不调用模型；判不准就不建任务（宁缺勿滥）。
TaskStore 落盘 tasks.json（与 mind_state.json 同目录，一位用户一份）。
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import time
from typing import Any, Dict, List, Optional, Tuple

KIND_CN = {"reminder": "提醒", "parcel": "快递", "note": "待办"}

# ---------- 原子 JSON 读写（state.py 同款做法） ----------


def load_json(path: str, default: Any) -> Any:
    try:
        with open(path, "r", encoding="utf-8-sig") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return default


def write_json(path: str, data: Any) -> None:
    try:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path) or ".", suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=1)
        os.replace(tmp, path)
    except OSError:
        pass


# ---------- 文本解析 ----------

_RX_TRIGGER = re.compile(
    r"提醒我|提醒一下|到时候提醒|到时候叫我|叫我|别忘了|不要忘了|别忘记|记一下|记得")
_RX_REL_MIN = re.compile(r"(半|\d+)\s*个?\s*分钟(之|以)?后")
_RX_REL_HOUR = re.compile(r"(半|\d+)\s*个?\s*小时(之|以)?后")
_RX_DAY = re.compile(
    r"(大后天|后天|明早|明天|明晚|今晚|今天|凌晨|早上|上午|中午|下午|傍晚|晚上|夜里"
    r"|(?:(?:周|星期|礼拜)([一二三四五六日天])))")
_RX_CLOCK = re.compile(r"(\d{1,2})\s*[点时:：]\s*(半|\d{1,2}\s*分?)?")
_RX_CN_CLOCK = re.compile(r"([零一二两三四五六七八九十]{1,3})\s*点")
_RX_PARCEL = re.compile(
    r"取件码|快递|包裹|驿站|丰巢|菜鸟|快递柜|代收|货架|顺丰|中通|圆通|申通|韵达|极兔|EMS")
_RX_CODE = re.compile(r"\d{4,}|[A-Z]{2}\d{6,}")

_WEEK = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "日": 0, "天": 0}
_CN_DIGIT = {"零": 0, "一": 1, "两": 2, "二": 2, "三": 3, "四": 4, "五": 5,
             "六": 6, "七": 7, "八": 8, "九": 9}
_NIGHT_WORDS = ("晚上", "夜里", "今晚", "明晚", "傍晚")
_MORNING_WORDS = ("早上", "上午", "明早")
_DAY_OFFSET = {"今天": 0, "今晚": 0, "明早": 1, "明天": 1, "明晚": 1,
               "后天": 2, "大后天": 3}


def _cn2num(s: str) -> Optional[int]:
    """中文数字 → 整数（支持到两位数：三、十二、二十三）。"""
    s = (s or "").strip()
    if not s:
        return None
    if "十" in s:
        a, _, b = s.partition("十")
        tens = _CN_DIGIT.get(a, 1) if a else 1
        ones = _CN_DIGIT.get(b, 0) if b else 0
        return tens * 10 + ones
    return _CN_DIGIT.get(s)


def _normalize_cn_clock(text: str) -> str:
    """把『三点』『十二点半』这类中文钟点转成阿拉伯数字，供后续正则统一解析。"""
    def rep(m):
        n = _cn2num(m.group(1))
        return f"{n}点" if n is not None else m.group(0)
    return _RX_CN_CLOCK.sub(rep, text)


def _mktime(y: int, mo: int, d: int, h: int, mi: int) -> float:
    import calendar
    try:
        return time.mktime((y, mo, d, h, mi, 0, 0, 0, -1))
    except (OverflowError, ValueError):
        return 0.0


def _apply_meridiem(hour: int, context: str) -> int:
    """按日期/时段词把钟点折算成 24 小时制。"""
    if context and any(w in context for w in _NIGHT_WORDS):
        return hour + 12 if hour < 12 else hour
    if context and any(w in context for w in _MORNING_WORDS):
        return hour
    if context and ("下午" in context or "中午" in context):
        return hour + 12 if hour < 12 else hour
    if context and "凌晨" in context:
        return hour if hour <= 12 else hour - 12
    # 没有时段词：早于 6 点的小时数多半指上午；其余原样
    return hour


def parse_when(text: str, now: float = 0.0) -> Tuple[Optional[float], str]:
    """从一句话里抠出时间。返回 (due_ts, 命中的时间短语)；抠不出返回 (None, "")。

    先相对（N分钟后/N小时后），再日期词 + 钟点；只有日期词没有钟点时给默认钟点
    （今晚→20:00，明早/早上→08:00，其余→09:00）。中文数字钟点先归一化。
    """
    now = now or time.time()
    text = _normalize_cn_clock(text)
    lt = time.localtime(now)
    # 1) 相对时间
    for rx, mult in ((_RX_REL_HOUR, 3600.0), (_RX_REL_MIN, 60.0)):
        m = rx.search(text)
        if not m:
            continue
        n = m.group(1)
        hours = 0.5 if n == "半" else float(n)
        due = now + hours * mult
        return due, m.group(0)
    # 2) 日期词 + 钟点
    dm = _RX_DAY.search(text)
    cm = _RX_CLOCK.search(text)
    if not dm and not cm:
        return None, ""
    # 上下文取"日期词到钟点"的整段，才不会把『明天下午』里的『下午』弄丢
    if dm and cm:
        s0, e0 = min(dm.start(), cm.start()), max(dm.end(), cm.end())
        context = text[s0:e0]
    else:
        context = dm.group(0) if dm else ""
    offset = 0
    if dm:
        wd = dm.group(2)
        if wd:
            target = _WEEK.get(wd, None)
            if target is not None:
                offset = (target - lt.tm_wday) % 7
                if offset == 0:
                    offset = 7  # “周五”默认指下一个周五，不是今天
        elif dm.group(0) in _DAY_OFFSET:
            offset = _DAY_OFFSET[dm.group(0)]
    if cm:
        hour = int(cm.group(1))
        minute = 30 if (cm.group(2) or "").strip() == "半" else \
            int(re.sub(r"\D", "", cm.group(2) or "") or 0)
        hour = _apply_meridiem(hour, context)
        if not (0 <= hour <= 23 and 0 <= minute <= 59):
            return None, ""
    else:
        if context in ("今晚", "晚上", "夜里", "傍晚"):
            hour, minute = 20, 0
        elif context in ("明早", "早上", "上午"):
            hour, minute = 8, 0
        else:
            hour, minute = 9, 0
    import datetime
    day = datetime.date(lt.tm_year, lt.tm_mon, lt.tm_mday) + datetime.timedelta(days=offset)
    due = _mktime(day.year, day.month, day.day, hour, minute)
    if not due:
        return None, ""
    if due <= now and not offset and not dm:
        # “7点”已经过了今天 → 大概率是明天早上/晚上
        due += 12 * 3600.0
        if due <= now:
            due += 12 * 3600.0
    if due <= now:
        due += 24 * 3600.0
    span_start = min(x.start() for x in (dm, cm) if x)
    span_end = max(x.end() for x in (dm, cm) if x)
    return due, text[span_start:span_end]


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def parse_task(text: str, now: float = 0.0) -> Optional[Dict[str, Any]]:
    """一条用户消息 → 任务（reminder/parcel）或 None。判不准就不建。"""
    now = now or time.time()
    text = _clean(str(text or ""))[:200]
    if len(text) < 4:
        return None
    text_n = _normalize_cn_clock(text)  # 时间短语剥离要在同一份归一化文本上做
    due, span = parse_when(text_n, now)
    if due and _RX_TRIGGER.search(text_n):
        task_text = text_n.replace(span, " ", 1) if span else text_n
        task_text = _RX_TRIGGER.sub(" ", task_text)
        task_text = _clean(re.sub(r"^[的到请帮麻烦我给把，,。;；！!？?\s]+", "",
                                  task_text))
        return {"kind": "reminder", "text": task_text or text,
                "due_ts": round(due, 1), "label": due_label({"due_ts": due}, now)}
    # 快递/取件：粘贴的短信一般带 4 位以上数字（取件码/单号），或本身就是完整一段
    if _RX_PARCEL.search(text) and (_RX_CODE.search(text) or len(text) >= 12):
        return {"kind": "parcel", "text": text[:80], "due_ts": None, "label": ""}
    return None


def due_label(task: Dict[str, Any], now: float = 0.0) -> str:
    due = float(task.get("due_ts") or 0)
    if not due:
        return ""
    now = now or time.time()
    delta = due - now
    when = time.strftime("%m-%d %H:%M", time.localtime(due))
    if task.get("done"):
        return f"{when}（已完成）"
    if task.get("notified"):
        return f"{when}（已提醒）"
    if delta < -600:
        return f"{when}（已过期）"
    if delta < 3600:
        return f"{when}（{max(1, int(delta // 60))}分钟后）"
    if delta < 86400:
        return f"{when}（{delta / 3600:.1f}小时后）"
    return f"{when}（{delta / 86400:.1f}天后）"


def in_quiet(now: float, quiet: Tuple[int, int]) -> bool:
    """安静时段判断（支持跨午夜，如 0-7 点）。安静时段只压闲聊，不压到期提醒。"""
    start, end = int(quiet[0]) % 24, int(quiet[1]) % 24
    if start == end:
        return False
    h = time.localtime(now).tm_hour
    if start < end:
        return start <= h < end
    return h >= start or h < end


def reminder_text(task: Dict[str, Any], now: float = 0.0) -> str:
    now = now or time.time()
    late = now - float(task.get("due_ts") or 0)
    suffix = "（比说好的时间晚了一点，抱歉）" if late > 600 else ""
    return f"⏰ 到点了，提醒你：{task['text']}{suffix}"


# ---------- 存储 ----------


class TaskStore:
    """一位用户的任务列表，落 tasks.json。每次操作读改写，文件小、频率低，够用。"""

    def __init__(self, folder: str):
        self.path = os.path.join(folder, "tasks.json")
        self.items: List[Dict[str, Any]] = []
        data = load_json(self.path, [])
        if isinstance(data, list):
            self.items = [t for t in data if isinstance(t, dict) and t.get("text")]

    def save(self) -> None:
        write_json(self.path, self.items)

    def add(self, text: str, due_ts: Optional[float], kind: str = "reminder") -> Dict[str, Any]:
        task = {
            "id": f"t{int(time.time() * 1000) % 10**10}",
            "kind": kind if kind in KIND_CN else "note",
            "text": text,
            "due_ts": float(due_ts) if due_ts else None,
            "created_at": time.time(),
            "notified": False,
            "notified_at": None,
            "attempts": 0,
            "done": False,
        }
        self.items.append(task)
        self.save()
        return task

    def pending(self) -> List[Dict[str, Any]]:
        rows = [t for t in self.items if not t.get("done")]
        rows.sort(key=lambda t: (t.get("due_ts") or float("inf"),
                                 t.get("created_at", 0)))
        return rows

    def due(self, now: float) -> List[Dict[str, Any]]:
        """到期未提醒、且重试次数没用完的任务。"""
        out = []
        for t in self.items:
            if t.get("done") or t.get("notified") or not t.get("due_ts"):
                continue
            if float(t["due_ts"]) <= now and int(t.get("attempts", 0)) < 3:
                out.append(t)
        return out

    def find(self, task_id: str) -> Optional[Dict[str, Any]]:
        for t in self.items:
            if t.get("id") == task_id:
                return t
        return None

    def mark_notified(self, task_id: str, ok: bool) -> None:
        t = self.find(task_id)
        if not t:
            return
        if ok:
            t["notified"] = True
            t["notified_at"] = time.time()
        else:
            t["attempts"] = int(t.get("attempts", 0)) + 1
            if t["attempts"] >= 3:
                t["notified"] = True  # 三次都没送出去，放弃并留痕
                t["failed"] = True
        self.save()

    def mark_done(self, task_id: str) -> Optional[Dict[str, Any]]:
        t = self.find(task_id)
        if t:
            t["done"] = True
            self.save()
        return t
