"""生活任务层：把短信里的“待办”接成可确认、可排期、可回执的任务状态机。

设计边界（与论文 §15 一致）：
  · 任务提醒走确定性即时通道，不进入念头阈值 u(t) → 不会被“想不想开口”延迟；
  · 任务层仍读 z(t) 快照，用情绪主导维与念头占比决定语气，但不改变触发时刻；
  · 短信原文、命中字段、情境依据（课表/关门/步行）全部落档，提醒理由可追溯；
  · 本模块不依赖 AstrBot，便于单测；发送函数由 main.py 注入。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, List, Optional

try:  # 日志是可选依赖：拿不到也不能让调度模块起不来
    from astrbot import logger
except Exception:  # noqa: BLE001
    import logging

    logger = logging.getLogger("shihai.tasks")

DEFAULT_CONTEXT: Dict[str, Any] = {
    "timezone": "Asia/Shanghai",
    "class_end": "16:00",
    "station_close": "18:00",
    "walk_minutes": 8,
    "pickup_location": "菜鸟驿站",
    "quiet_hours": [23, 7],
    "remind_before_close_minutes": 90,
}

STATUS_LABELS = {
    "pending_confirm": "待确认",
    "awaiting_confirm": "待确认",
    "planned": "已排期",
    "reminded": "已提醒",
    "done": "已取/已办",
    "archived": "已归档",
    "ignored": "已忽略",
    "deferred": "已延后",
    "expired": "已过期",
}

# 自测短信的识别口径（2026-12-11）。/短信测试 用 sender=TEST；链路自检短信
# 来自自己手机号或 10086。这些不许变成真实待办。
TEST_SENDERS = {"TEST", "DEMO", "TEST_SENDER", "测试", "测试机"}
TEST_MARKS = ("链路自检", "测试短信", "自测短信")


def _is_test_record(rec: Dict[str, Any]) -> bool:
    sender = str(rec.get("sender") or "").strip()
    text = str(rec.get("text") or "")
    if sender.upper() in TEST_SENDERS or sender in TEST_SENDERS:
        return True
    return any(mark in text for mark in TEST_MARKS)

ACTIVE_STATUSES = ("pending_confirm", "awaiting_confirm", "planned",
                   "reminded", "deferred")

CONFIRM_RX = re.compile(
    r"(确认|安排|排一下|帮我取|帮我去|顺路取|我去取|知道了|收到|可以|行)")
IGNORE_RX = re.compile(r"(忽略|不用|不取|取消|算了|先不管)")
DONE_RX = re.compile(r"(已取|取了|拿到|取到|办好了|办完|完成)")
DEFER_RX = re.compile(r"(延后|晚点|等会|下午再|晚上再|明天再)")
# 口述补录时从自由文本里抠取件码（"取件码 5-2-108" / "凭 8-1-302 取"）
PICKUP_MANUAL_RE = re.compile(
    r"(?:取件码|提货码|取货码|领件码)[码号:：\s]*([0-9A-Za-z\-]{3,15})"
    r"|(?<![0-9A-Za-z])([0-9]{1,3}-[0-9]{1,2}-[0-9]{2,5})(?![0-9A-Za-z])"
)
TASK_WORD_RX = re.compile(r"(快递|取件|包裹|任务|待办|驿站|取一下)")

# 明确回执白名单（2026-12-14 移植自队友的 fix/personality-tuning）。
# 旧口径 CONFIRM_RX 是子串正则，含“知道了/收到/可以/行”，鑫鑫随口回一个“行”
# 就会被当成确认取件并排出时间——这就是“回执误触发”的根。现在只认下面这些
# 整句，第二个词可以带任务编号 tk_xxxxxxxxxx。
TASK_REPLIES = {
    "确认": "confirm", "确认取快递": "confirm",
    "已取": "done", "取了": "done", "取到了": "done",
    "快递已取": "done", "取了快递": "done",
    "忽略": "ignore", "不取了": "ignore", "不用取了": "ignore",
    "延后": "defer", "延后取快递": "defer",
}
TASK_ID_RX = re.compile(r"tk_[0-9a-f]{10}")


def _now_hm(now: float) -> str:
    return time.strftime("%H:%M", time.localtime(now))


def _parse_hm(value: str) -> Optional[datetime]:
    try:
        return datetime.strptime(str(value).strip(), "%H:%M")
    except (TypeError, ValueError):
        return None


def _today_at(now: float, hm: str) -> Optional[datetime]:
    parsed = _parse_hm(hm)
    if parsed is None:
        return None
    base = datetime.fromtimestamp(now).replace(second=0, microsecond=0)
    return base.replace(hour=parsed.hour, minute=parsed.minute)


def _atomic_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=1)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _short(text: str, limit: int = 120) -> str:
    text = re.sub(r"\s+", " ", str(text or "")).strip()
    return text[:limit]


class TaskStore:
    """tasks.json 的唯一读写入口；坏文件不覆盖，回退空表。"""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.data: Dict[str, Any] = {"version": 1, "tasks": []}
        self.load()

    def load(self) -> None:
        try:
            if self.path.exists():
                raw = json.loads(self.path.read_text(encoding="utf-8-sig"))
                if isinstance(raw, dict) and isinstance(raw.get("tasks"), list):
                    self.data = raw
                elif isinstance(raw, list):
                    self.data = {"version": 1, "tasks": raw}
        except (OSError, ValueError, TypeError):
            self.data = {"version": 1, "tasks": []}

    def save(self) -> None:
        _atomic_json(self.path, self.data)

    @property
    def tasks(self) -> List[Dict[str, Any]]:
        return self.data.setdefault("tasks", [])

    def find(self, task_id: str) -> Optional[Dict[str, Any]]:
        task_id = str(task_id or "").strip()
        for task in self.tasks:
            if str(task.get("id", "")) == task_id:
                return task
        return None

    def latest_active(self) -> Optional[Dict[str, Any]]:
        active = [t for t in self.tasks if t.get("status") in ACTIVE_STATUSES]
        return max(active, key=lambda t: float(t.get("created_at", 0))) if active else None


class TaskEngine:
    """短信 → 任务卡 → 确认/排期 → 提醒 → 已取 → 归档。"""

    def __init__(
        self,
        data_dir: Path,
        send_text: Optional[Callable[[str], Awaitable[bool]]] = None,
        sms_records_path: Optional[Path] = None,
        context_path: Optional[Path] = None,
        schedule: Optional[Any] = None,
    ):
        self.data_dir = Path(data_dir)
        self.store = TaskStore(self.data_dir / "tasks.json")
        self.events_path = self.data_dir / "task_events.jsonl"
        # 课表（behavior/schedule.py 的 ScheduleStore）；有就用它算今天几点下课，
        # 没有（单测、CLI）才退回 task_context.json 里的 class_end 单值。
        self.schedule = schedule
        self.context_path = Path(context_path) if context_path else (
            self.data_dir / "task_context.json")
        self.sms_records_path = Path(sms_records_path) if sms_records_path else None
        self.send_text = send_text
        self.context = self._load_context()
        self._ingested: set[str] = set()
        for task in self.store.tasks:
            ref = str((task.get("source") or {}).get("ref", ""))
            if ref:
                self._ingested.add(ref)

    # ---------- 配置与落档 ----------

    def _load_context(self) -> Dict[str, Any]:
        data = dict(DEFAULT_CONTEXT)
        try:
            if self.context_path.exists():
                raw = json.loads(self.context_path.read_text(encoding="utf-8-sig"))
                if isinstance(raw, dict):
                    data.update({k: v for k, v in raw.items() if k in data or k == "source"})
        except (OSError, ValueError, TypeError):
            pass
        try:
            if not self.context_path.exists():
                _atomic_json(self.context_path, data)
        except OSError:
            pass
        return data

    def set_context(self, **patch: Any) -> Dict[str, Any]:
        for key, value in patch.items():
            if key in DEFAULT_CONTEXT and value not in (None, ""):
                self.context[key] = value
        self.context["source"] = "user_configured"
        _atomic_json(self.context_path, self.context)
        return dict(self.context)

    def _event(self, task: Dict[str, Any], kind: str, note: str = "") -> None:
        row = {
            "ts": time.time(),
            "task_id": task.get("id", ""),
            "kind": kind,
            "status": task.get("status", ""),
            "note": _short(note, 240),
        }
        try:
            with self.events_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")
        except OSError:
            pass

    # ---------- 短信摄入 ----------

    def ingest_sms(self, now: Optional[float] = None) -> List[Dict[str, Any]]:
        if not self.sms_records_path or not self.sms_records_path.exists():
            return []
        try:
            records = json.loads(self.sms_records_path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError, TypeError):
            return []
        if not isinstance(records, list):
            return []
        created: List[Dict[str, Any]] = []
        for rec in records:
            if not isinstance(rec, dict) or not rec.get("express"):
                continue
            if _is_test_record(rec):
                # 自测短信（/短信测试、10086 自检、自己手机号转发）不许长成待办，
                # 否则"未来管理"里会堆一串同一个取件码的假任务
                continue
            ref = str(rec.get("dedup") or hashlib.md5(
                f"{rec.get('sender')}|{rec.get('text')}|{rec.get('ts')}".encode()).hexdigest())
            if ref in self._ingested:
                continue
            task = self._from_express(rec, ref)
            if task is None:
                continue
            self.store.tasks.append(task)
            self._ingested.add(ref)
            self._event(task, "discovered", "短信解析命中快递字段")
            created.append(task)
        if created:
            self.store.save()
        return created

    def _from_express(self, rec: Dict[str, Any], ref: str) -> Optional[Dict[str, Any]]:
        exp = rec.get("express") or {}
        if not isinstance(exp, dict):
            return None
        carrier = _short(exp.get("carrier", "快递"), 40)
        pickup = _short(exp.get("pickup", ""), 60)
        raw_text = str(rec.get("text") or exp.get("summary") or "")
        m_place = re.search(r"(菜鸟驿站[^，,。；;\s]*)", raw_text)
        place = _short(exp.get("location") or exp.get("place")
                       or (m_place.group(1) if m_place else ""), 80)
        location = _short(place or self.context.get("pickup_location", ""), 80)
        # title 只放承运商；取件码属于 evidence，由 format_card/format_reminder 单独显示，
        # 不再拼进括号（否则看起来像房间号，且会和正文的“取件码”重复）
        title = f"取快递：{carrier}"
        now = float(rec.get("ts") or time.time())
        task_id = "tk_" + hashlib.sha1(ref.encode("utf-8")).hexdigest()[:10]
        return {
            "id": task_id,
            "kind": "express_pickup",
            "title": title,
            "status": "pending_confirm",
            "created_at": now,
            "updated_at": now,
            "source": {
                "channel": "sms",
                "ref": ref,
                "from": _short(rec.get("sender", ""), 40),
                "time": str(rec.get("time") or ""),
                "raw": _short(rec.get("text", ""), 220),
            },
            "evidence": {
                "carrier": carrier,
                "pickup": pickup,
                "waybill": _short(exp.get("waybill", ""), 80),
                "phone_tail": _short(exp.get("phone_tail", ""), 20),
                "status": _short(exp.get("status", ""), 80),
                "place": place or location,
            },
            "location": location or place,
            "window_start": None,
            "window_end": None,
            "remind_at": None,
            "defer_until": None,
            "last_notify_at": 0.0,
            "history": [{"at": now, "from": "sms", "to": "pending_confirm",
                         "by": "system", "note": "短信解析为快递待办"}],
        }

    # ---------- 状态机 ----------

    def _transition(self, task: Dict[str, Any], to: str, by: str, note: str = "") -> None:
        old = str(task.get("status", ""))
        task["status"] = to
        task["updated_at"] = time.time()
        task.setdefault("history", []).append({
            "at": task["updated_at"], "from": old, "to": to, "by": by,
            "note": _short(note, 160),
        })
        self._event(task, "transition", f"{old}→{to} {note}")

    def _schedule_state(self, now: float) -> tuple:
        """(课表是否可用, 今天最后一节课的下课时刻)。

        三态要分清：
          · 没配课表 / 课表坏了 → (False, None)，退回 task_context 的 class_end；
          · 有课表、今天有课 → (True, 最晚那节的下课时刻)；
          · 有课表、今天没课 → (True, None)，按"没课"排，不硬套一个下课点。
        """
        sch = self.schedule
        if sch is None:
            return False, None
        try:
            week = int(sch.current_week(now))
            weekday = datetime.fromtimestamp(now).isoweekday()  # 1=周一 … 7=周日
            courses = sch.courses_of(week, weekday) or []
        except Exception:  # noqa: BLE001 - 课表坏了不能拦着取快递
            return False, None
        latest: Optional[datetime] = None
        for course in courses:
            try:
                _start_hm, end_hm = sch.span(course)
            except Exception:  # noqa: BLE001
                continue
            end_dt = _today_at(now, str(end_hm))
            if end_dt and (latest is None or end_dt > latest):
                latest = end_dt
        return True, latest

    def _plan_window(self, now: float) -> Dict[str, Any]:
        close = _today_at(now, str(self.context.get("station_close", "18:00")))
        walk = max(1, int(self.context.get("walk_minutes", 8) or 8))
        lead = max(1, int(self.context.get("remind_before_close_minutes", 90) or 90))
        now_dt = datetime.fromtimestamp(now)
        if close is None:
            return {"start": now, "end": now + 2 * 3600, "walk": walk,
                    "reason": "按当前时间安排", "immediate": True}
        if close <= now_dt:
            # 今天已经关门了，直接判不可行，交给 plan() 说“今天来不及”。
            # 旧写法把 close 顺延到明天，却仍拿今天的下课时间算出发，会排出
            # “18:15 出发、赶在（明天）18:00 关门前”这种自相矛盾的条。
            return {"start": now, "end": close.timestamp(), "walk": walk,
                    "immediate": True, "infeasible": True,
                    "reason": f"驿站 {close.strftime('%H:%M')} 已经关门"}

        schedule_known, class_end = self._schedule_state(now)
        if not schedule_known:
            # 没接课表（单测、CLI、课表坏了）：退回手填的 class_end，别把功能整个关掉
            class_end = _today_at(now, str(self.context.get("class_end", "16:00")))
        if class_end is None:
            # 今天没课：不编一个"下课时间"，改成关门前 lead 分钟起身
            ideal_start = close - timedelta(minutes=lead)
            basis = "今天没课"
        else:
            # 下课那一刻才是出发时刻。2026-12-12 之前这里写的是“下课减 10 分钟”，
            # 等于让人在上课中间往外走，计划书里“15:05 下课、14:55 出发”的矛盾就是它。
            ideal_start = class_end
            basis = f"{class_end.strftime('%H:%M')} 下课"

        # 理想出发时刻已经过去：这是“现在就该走”的即时单，不是提前规划
        immediate = ideal_start < now_dt
        start_dt = (now_dt + timedelta(minutes=5)) if immediate else ideal_start
        if start_dt + timedelta(minutes=walk) >= close:
            # 出发时刻加上步行时间已经越过关门时间。旧写法把它硬挤成
            # close - walk，等于凭空造一个出发时间，接着还会在关门后继续提醒。
            # 现在直接判不可行，交给 plan() 置 expired，不再排期。
            arrive = start_dt + timedelta(minutes=walk)
            return {"start": start_dt.timestamp(), "end": close.timestamp(),
                    "walk": walk, "immediate": immediate, "infeasible": True,
                    "reason": f"驿站 {close.strftime('%H:%M')} 关门，"
                              f"{start_dt.strftime('%H:%M')} 出发步行 {walk} 分钟，"
                              f"约 {arrive.strftime('%H:%M')} 才到，赶不上"}
        start = start_dt.timestamp()
        end = close.timestamp()
        if immediate:
            # 不再把“now+5 兜底”包装成“最顺路”，如实说明现在走、几点到
            arrive = start_dt + timedelta(minutes=walk)
            reason = (f"现在出发，步行 {walk} 分钟，"
                      f"约 {arrive.strftime('%H:%M')} 到，"
                      f"赶在驿站 {close.strftime('%H:%M')} 关门前")
        elif class_end is not None:
            reason = (f"{basis}，"
                      f"驿站 {close.strftime('%H:%M')} 关门，"
                      f"步行 {walk} 分钟，"
                      f"{start_dt.strftime('%H:%M')} 出发最顺路")
        else:
            reason = (f"{basis}，"
                      f"驿站 {close.strftime('%H:%M')} 关门，"
                      f"{start_dt.strftime('%H:%M')} 去取比较从容")
        return {"start": start, "end": end, "reason": reason,
                "walk": walk, "immediate": immediate}

    def plan(self, task: Dict[str, Any], now: Optional[float] = None,
             by: str = "user") -> str:
        now = float(now or time.time())
        window = self._plan_window(now)
        if window.get("infeasible") or float(window.get("end") or 0) < now:
            self._transition(task, "expired", "system", "计划时已过关门时间")
            self.store.save()
            return f"今天这个时间点来不及了：{task.get('title', '')}。明天再取，或回我「延后」。"
        task["window_start"] = window["start"]
        task["window_end"] = window["end"]
        task["walk_minutes"] = int(window.get("walk") or 8)
        task["plan_reason"] = window["reason"]
        if window.get("immediate"):
            # 已到该出发的点：这条“排好了”本身就是即时提醒，remind_at 留空，
            # tick 不再发第二条，避免同一件事几分钟内重复
            task["remind_at"] = None
            self._transition(task, "planned", by, window["reason"])
            self.store.save()
            return self.format_planned(task, immediate=True)
        task["remind_at"] = max(now, window["start"] - 10 * 60)
        self._transition(task, "planned", by, window["reason"])
        self.store.save()
        return self.format_planned(task)

    def mark_done(self, task: Dict[str, Any], now: Optional[float] = None,
                  by: str = "user") -> str:
        now = float(now or time.time())
        self._transition(task, "done", by, "用户确认已取/已办")
        task["completed_at"] = now
        self._transition(task, "archived", "system", "完成后归档")
        self.store.save()
        return f"已归档：{task.get('title', '')}。这件事不再提醒。"

    def mark_ignored(self, task: Dict[str, Any], now: Optional[float] = None,
                     by: str = "user") -> str:
        now = float(now or time.time())
        self._transition(task, "ignored", by, "用户选择忽略")
        self.store.save()
        return f"已忽略：{task.get('title', '')}。需要时再说一声。"

    def defer(self, task: Dict[str, Any], now: Optional[float] = None,
              by: str = "user") -> str:
        now = float(now or time.time())
        task["defer_until"] = now + 60 * 60
        task["remind_at"] = task["defer_until"]
        self._transition(task, "deferred", by, "延后 1 小时")
        self.store.save()
        return f"先记着：{task.get('title', '')}。一小时后我再提醒你。"

    # ---------- 提醒 ----------

    def _mood_prefix(self, state: Dict[str, Any]) -> str:
        mood = str(state.get("e_dom", "") or "")
        return {
            "happy": "我心情正好，",
            "love": "我正惦记着你，",
            "sad": "我有点担心你，",
            "angry": "我压着一点急，",
            "fear": "我怕你忘了，",
            "surprise": "我刚想起来，",
        }.get(mood, "")

    def _is_quiet(self, now: float) -> bool:
        quiet = self.context.get("quiet_hours") or []
        try:
            start, end = int(quiet[0]), int(quiet[1])
        except (TypeError, ValueError, IndexError):
            return False
        hour = time.localtime(now).tm_hour
        if start <= end:
            return start <= hour < end
        return hour >= start or hour < end

    async def tick(self, now: Optional[float] = None,
                   state: Optional[Dict[str, Any]] = None) -> List[str]:
        now = float(now or time.time())
        state = state or {}
        created = self.ingest_sms(now)
        sent: List[str] = []
        # 新任务先发“待确认”卡；重启后未发出的待确认任务也补发，同一轮最多一张
        pending_cards = [t for t in self.store.tasks
                         if t.get("status") == "pending_confirm"
                         and not float(t.get("last_notify_at") or 0)]
        if pending_cards:
            task = max(pending_cards, key=lambda t: float(t.get("created_at", 0)))
            if await self._send_card(task, state):
                sent.append(task.get("id", ""))
        # 关门前已来不及：直接作废，别再补发一条“该去取快递了”。
        # 旧逻辑要等窗口过去 1 小时才置 expired，中间这段 tick 一跑就会把
        # 过期提醒发出去——18:00 关门、18:10 仍然提醒，就是这里漏的。
        expired_any = False
        for t in self.store.tasks:
            if t.get("status") not in ("planned", "deferred"):
                continue
            end = float(t.get("window_end") or 0)
            try:
                walk = int(t.get("walk_minutes") or self.context.get("walk_minutes", 8) or 8)
            except (TypeError, ValueError):
                walk = 8
            if end and now + walk * 60 > end:
                self._transition(t, "expired", "system", "关门前已来不及")
                expired_any = True
        if expired_any:
            self.store.save()
        # 已排期/延后到点的任务：确定性即时提醒，不看 u(t) 阈值
        due = [t for t in self.store.tasks
               if t.get("status") in ("planned", "deferred")
               and t.get("remind_at")
               and float(t.get("remind_at") or 0) <= now]
        if due:
            due.sort(key=lambda t: float(t.get("remind_at") or 0))
            task = due[0]
            if not self._is_quiet(now):
                text = self.format_reminder(task, state)
                if await self._send(text):
                    self._transition(task, "reminded", "system", "到点提醒")
                    task["last_notify_at"] = now
                    self.store.save()
                    sent.append(task.get("id", ""))
        # 窗口已过：标记过期，避免第二天继续提醒
        for task in self.store.tasks:
            if task.get("status") in ("planned", "reminded", "deferred"):
                end = float(task.get("window_end") or 0)
                if end and now > end + 3600:
                    self._transition(task, "expired", "system", "任务窗口已过")
        self.store.save()
        return sent

    async def _send(self, text: str) -> bool:
        """发送一条主动消息。

        这里原来把三种失败压成同一个 False，且不留任何痕迹：send_text 未注入、
        抛异常、接口返回空。表现就是"该提醒的没提醒""她明明说了却没人收到"，
        事后只能翻聊天记录才发现。主动消息是无人值守链路，丢了必须留证据。
        """
        if not text:
            return False
        if not self.send_text:
            logger.warning("[tasks] send_text 未注入，主动消息被丢弃 | text=%.40s", text)
            return False
        try:
            result = await self.send_text(text)
        except Exception as exc:  # noqa: BLE001 - 发送失败不能打断调度循环
            logger.warning("[tasks] 主动消息发送异常 %s: %s | text=%.40s",
                           type(exc).__name__, exc, text)
            return False
        if not result:
            logger.warning("[tasks] 主动消息发送返回空，可能适配器未就绪或会话无效 | text=%.40s",
                           text)
        return bool(result)

    async def _send_card(self, task: Dict[str, Any], state: Dict[str, Any]) -> bool:
        text = self.format_card(task, state)
        ok = await self._send(text)
        if ok:
            self._transition(task, "awaiting_confirm", "system", "已发任务卡")
            task["last_notify_at"] = time.time()
            self.store.save()
        return ok

    # ---------- 文本 ----------

    def format_card(self, task: Dict[str, Any], state: Dict[str, Any] | None = None) -> str:
        ev = task.get("evidence") or {}
        bits = [f"有一件要你点头的事：{task.get('title', '待办')}"]
        if ev.get("place"):
            bits.append(f"地点：{ev['place']}")
        if ev.get("pickup"):
            bits.append(f"取件码：{ev['pickup']}")
        if ev.get("status"):
            bits.append(f"状态：{ev['status']}")
        # 短信原文只落档（source.raw）供追溯，不再贴进任务卡——避免把原始日志暴露到聊天里
        bits.append(f"回「确认 {task.get('id', '')}」我就排时间；"
                    f"回「忽略 {task.get('id', '')}」就不提醒。")
        return "\n".join(bits)

    def format_planned(self, task: Dict[str, Any], immediate: bool = False) -> str:
        reason = task.get("plan_reason") or "按当前时间安排"
        if immediate:
            return (f"排好了：{task.get('title', '')}\n"
                    f"{reason}。现在去正好，我不再重复催你；"
                    f"取完回「已取 {task.get('id', '')}」就归档。")
        return (f"排好了：{task.get('title', '')}\n"
                f"{reason}。到点我叫你；取完回「已取 {task.get('id', '')}」就归档。")

    def format_reminder(self, task: Dict[str, Any],
                        state: Optional[Dict[str, Any]] = None) -> str:
        state = state or {}
        prefix = self._mood_prefix(state)
        reason = task.get("plan_reason") or "现在出发比较顺路"
        ev = task.get("evidence") or {}
        line = f"{prefix}该去取快递了：{task.get('title', '')}"
        if ev.get("pickup"):
            line += f"，取件码 {ev['pickup']}"
        line += (f"。{reason}。取完回「已取 {task.get('id', '')}」，我就归档。")
        return line

    def format_list(self) -> str:
        active = [t for t in self.store.tasks if t.get("status") in ACTIVE_STATUSES]
        if not active:
            return "现在没有待办任务。"
        lines = ["【生活任务】"]
        for task in sorted(active, key=lambda t: float(t.get("created_at", 0)),
                           reverse=True)[:8]:
            label = STATUS_LABELS.get(str(task.get("status")), task.get("status"))
            line = f"- {task.get('id')}｜{label}｜{task.get('title', '')}"
            if task.get("plan_reason"):
                line += f"｜{task['plan_reason']}"
            lines.append(line)
        return "\n".join(lines)

    # ---------- 用户回执 ----------

    def create_manual(self, text: str, now: Optional[float] = None,
                      by: str = "owner") -> str:
        """口述补录：短信链路断了，鑫鑫说"顺丰到了，取件码 5-2-108"也能记一条。

        2026-12-11 加。原来只有短信这一条入路，SmsForwarder 一断，
        "未来管理"就彻底空着。这条是兜底：需要 AsyncIO 无关、纯本地。
        """
        text = str(text or "").strip()
        now = float(now or time.time())
        if not text:
            return '要记快递的话，把取件码或“哪家快递、放哪儿了”说清就行。'
        m = PICKUP_MANUAL_RE.search(text)
        pickup = ((m.group(1) or m.group(2) or "") if m else "")
        if not pickup:
            return "没听出取件码。再说一次，比如「顺丰，取件码 5-2-108」。"
        carrier = "快递"
        for name in ("顺丰", "京东", "中通", "圆通", "申通", "韵达",
                     "邮政", "极兔", "菜鸟", "丰巢", "德邦"):
            if name in text:
                carrier = name
                break
        m_place = re.search(r"(菜鸟驿站[^，,。；;\s]*|丰巢[^，,。；;\s]*)", text)
        place = m_place.group(1) if m_place else ""
        ref = "manual:" + hashlib.md5(text.encode("utf-8")).hexdigest()[:16]
        if ref in self._ingested:
            return "这条刚才已经记过了。"
        rec = {
            "ts": int(now),
            "sender": "manual",
            "text": text,
            "express": {
                "carrier": carrier, "pickup": pickup, "status": "到站待取",
                "place": place, "waybill": "", "phone_tail": "", "summary": text,
            },
        }
        task = self._from_express(rec, ref)
        if task is None:
            return "没建成待办，稍后再说一次。"
        task["source"]["channel"] = "manual"
        task["source"]["from"] = "鑫鑫口述"
        self.store.tasks.append(task)
        self._ingested.add(ref)
        self._event(task, "discovered", "手动记入快递（短信未到达）")
        self.store.save()
        return (f"记下了：取快递 {carrier}"
                + (f" · 取件码 {pickup}" if pickup else "")
                + "。要现在安排吗？")

    def handle_text(self, text: str, now: Optional[float] = None,
                    by: str = "owner") -> Optional[str]:
        """只认明确的整句回执：确认 / 已取 / 忽略 / 延后（可带任务编号）。

        2026-12-14 移植自 fix/personality-tuning。旧实现用正则子串匹配，
        “知道了/收到/可以/行”都算确认，鑫鑫随口一句“行”就被排成取件任务，
        这是“回执误触发”的根。现在改成整句白名单，并且：

        - 只有一条待办时允许省略编号；
        - 有多条待办时必须带 tk_xxxxxxxxxx，否则不猜、反问要编号；
        - 消息里出现的其它内容一律不管，交回正常对话流程，不抢聊天。
        """
        parts = str(text or "").strip().rstrip("。！!？? ").split()
        if not 1 <= len(parts) <= 2:
            return None
        action = TASK_REPLIES.get(parts[0])
        if action is None:
            return None
        now = float(now or time.time())
        active = [t for t in self.store.tasks if t.get("status") in ACTIVE_STATUSES]
        if len(parts) == 2:
            if not TASK_ID_RX.fullmatch(parts[1]):
                return None
            task = self.store.find(parts[1])
            if task is None:
                return "找不到这个任务，请核对任务卡上的编号。"
        else:
            if not active:
                return None
            if len(active) > 1:
                return (f"现在有 {len(active)} 条待办，回复「{parts[0]} 任务编号」"
                        f"指定哪一条，编号写在各自的任务卡上。")
            task = active[0]
        status = task.get("status")
        if action == "confirm":
            if status in ("pending_confirm", "awaiting_confirm", "deferred", "expired"):
                return self.plan(task, now, by)
            if status in ("planned", "reminded"):
                return f"已经在计划里了：{task.get('title', '')}。到点我会提醒你。"
            return f"这条现在是「{STATUS_LABELS.get(status, status)}」，不用再确认。"
        if status not in ACTIVE_STATUSES:
            return f"这条现在是「{STATUS_LABELS.get(status, status)}」，不用改了。"
        if action == "done":
            return self.mark_done(task, now, by)
        if action == "ignore":
            return self.mark_ignored(task, now, by)
        return self.defer(task, now, by)

    def find_by_text(self, text: str) -> Optional[Dict[str, Any]]:
        text = str(text or "")
        for task in self.store.tasks:
            if task.get("id") in text:
                return task
        return self.store.latest_active()

    def _resolve_tool_task(self, task_id: str) -> tuple:
        """LLM 工具用：优先按编号定位，只在"恰好一条待办"时才兜底猜最新一条。

        2026-12-14：原来一律 latest_active()，多条待办时 LLM 说"取到了"会归档
        错的那条。现在多条一律要求编号，不再替用户猜。
        """
        tid = str(task_id or "").strip()
        if tid:
            task = self.store.find(tid)
            if task is None:
                return None, "找不到这个任务。用 task_list 查看当前待办的编号。"
            return task, ""
        active = [t for t in self.store.tasks if t.get("status") in ACTIVE_STATUSES]
        if not active:
            return None, "现在没有待办任务。"
        if len(active) > 1:
            return None, ("现在有多条待办，请先看 task_list 里的编号，"
                          "再指定要操作哪一条。")
        return active[0], ""

    def tool_confirm(self, task_id: str = "", note: str = "") -> str:
        task, err = self._resolve_tool_task(task_id)
        if task is None:
            return err
        if task.get("status") in ("pending_confirm", "awaiting_confirm",
                                  "deferred", "expired"):
            return self.plan(task, by="tool")
        return (f"{task.get('title', '')} 当前是 "
                f"{STATUS_LABELS.get(task.get('status'), task.get('status'))}，"
                f"不需要再确认。")

    def tool_done(self, task_id: str = "") -> str:
        task, err = self._resolve_tool_task(task_id)
        if task is None:
            return err
        if task.get("status") not in ACTIVE_STATUSES:
            return (f"这条现在是 "
                    f"「{STATUS_LABELS.get(task.get('status'), task.get('status'))}」，"
                    f"不用再改。")
        return self.mark_done(task, by="tool")

    def tool_ignore(self, task_id: str = "") -> str:
        task, err = self._resolve_tool_task(task_id)
        if task is None:
            return err
        if task.get("status") not in ACTIVE_STATUSES:
            return (f"这条现在是 "
                    f"「{STATUS_LABELS.get(task.get('status'), task.get('status'))}」，"
                    f"不用再改。")
        return self.mark_ignored(task, by="tool")
