"""课表：周次/单双周计算、被动查询、课前提醒判定与去重。
"""
from __future__ import annotations

import json
import random
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional

from astrbot.api import logger


# 课前提醒随机文案：每个模板都含 lead/name/hm/location 四个关键信息，
# 只随机"包装"语气，避免同一句话反复发。
_CLASS_REMIND_TEMPLATES = [
    "鑫鑫，再过{lead}分钟就是{name}啦（{hm}，{location}），慢慢收拾，别迟到哦。",
    "{name}还有{lead}分钟就开始了，{hm}在{location}，我提前喊你一声，路上别急。",
    "鑫鑫，提醒一下～{hm}的{name}，{location}，还有{lead}分钟，东西带齐了吗？",
    "要上{name}啦，{hm}、{location}，倒计时{lead}分钟，走吧，别让老师等你。",
    "鑫鑫，{name}在{lead}分钟后，{hm}于{location}，我记着呢，安心出门就好。",
    "叮——{name}预警：{hm}，{location}，还剩{lead}分钟，伸个懒腰出发吧。",
]


def _valid_hm(s: str) -> bool:
    """HH:MM 校验。
"""
    try:
        hh, mm = (int(x) for x in str(s).strip().split(":"))
    except (ValueError, TypeError):
        return False
    return 0 <= hh <= 23 and 0 <= mm <= 59


def _class_reminder_text(lead: int, name: str, hm: str, location: str) -> str:
    tpl = random.choice(_CLASS_REMIND_TEMPLATES)
    return tpl.format(lead=lead, name=name, hm=hm, location=location)


class ScheduleStore:
    def __init__(self, json_path: Path, fired_path: Path,
                 watcher_interval: int):
        self.json_path = Path(json_path)
        self.fired_path = Path(fired_path)
        self.watcher_interval = int(watcher_interval)
        self._data: Dict[str, Any] = {}
        self.reload()

    def reload(self) -> None:
        with open(self.json_path, encoding="utf-8") as fh:
            self._data = json.load(fh)
        logger.info(
            "[课表] 已加载 %d 条排课、%d 个节次",
            len(self._data.get("courses", [])),
            len(self._data.get("sections", {})))

    def current_week(self, now: Optional[float] = None) -> int:
        dt = datetime.fromtimestamp(now or time.time())
        monday = dt.date() - timedelta(days=dt.weekday())
        w1 = date.fromisoformat(self._data["meta"]["week1_monday"])
        return (monday - w1).days // 7 + 1

    @staticmethod
    def _course_active_in(course: Dict[str, Any], week: int) -> bool:
        lo, hi = course["week_range"]
        if not (lo <= week <= hi):
            return False
        parity = course.get("parity", "all")
        if parity == "even":
            return week % 2 == 0
        if parity == "odd":
            return week % 2 == 1
        return True

    def courses_of(self, week: int, weekday: int) -> List[Dict[str, Any]]:
        out = [c for c in self._data["courses"]
               if int(c["weekday"]) == weekday
               and self._course_active_in(c, week)]
        return sorted(out, key=lambda c: int(c["start"]))

    def _block_of(self, sec: int) -> Optional[Dict[str, str]]:
        """返回包含该节次的课块（{start, end}）；无 blocks 或不在块内时 None。
"""
        blocks = self._data.get("blocks") or {}
        for key, blk in blocks.items():
            try:
                lo, hi = (int(x) for x in str(key).split("-"))
            except (ValueError, TypeError):
                continue
            if lo <= sec <= hi:
                return blk
        return None

    def span(self, course: Dict[str, Any]) -> tuple[str, str]:
        """一节课真实的 (上课, 下课) 时间。

    10:05 当上课时间。块缺失时才退回 sections，兼容没写 blocks 的旧课表。

"""
        st, en = int(course["start"]), int(course["end"])
        blk = self._block_of(st)
        if blk is not None and self._block_of(en) is blk:
            return str(blk["start"]), str(blk["end"])
        secs = self._data["sections"]
        return str(secs[str(st)]), str(secs[str(en)])

    def _start_ts(self, now: float, course: Dict[str, Any]) -> float:
        hm = self.span(course)[0]
        base = datetime.fromtimestamp(now)
        hh, mm = (int(x) for x in hm.split(":"))
        return base.replace(hour=hh, minute=mm, second=0,
                            microsecond=0).timestamp()

    @staticmethod
    def _display_name(course: Dict[str, Any]) -> str:
        return course.get("short") or course["name"]

    def format_day(self, week: int, weekday: int, title: str = "") -> str:
        courses = self.courses_of(week, weekday)
        if not courses:
            return (title + "这天没课。") if title else "这天没课。"
        lines = [title] if title else []
        for c in courses:
            hm, end_hm = self.span(c)
            note = str(c.get("note") or "").strip()
            tail = f"，{note}" if note else ""
            lines.append(
                f"第{c['start']}-{c['end']}节 {hm}-{end_hm} "
                f"{self._display_name(c)}（{c['location']}{tail}）")
        return "\n".join(lines)

    def due_reminders(self, now: float, lead_minutes: int,
                      is_quiet: bool) -> List[tuple]:
        """返回此刻到提醒窗口、且当天未去重的 (day_key, key, message)。

    只判定、不写 fired：调用方发送成功后再调 mark_fired，
    这样发送失败时下一轮仍会重试，不会因提前标记而丢提醒。

"""
        if is_quiet:
            return []
        dt = datetime.fromtimestamp(now)
        week = self.current_week(now)
        weekday = dt.weekday() + 1
        day_key = dt.strftime("%Y-%m-%d")
        fired = self._load_fired().get(day_key, [])
        result: List[tuple] = []
        for c in self.courses_of(week, weekday):
            start_ts = self._start_ts(now, c)
            remind_ts = start_ts - lead_minutes * 60
            if remind_ts <= now < start_ts:
                key = f"{c['short']}|{c['start']}-{c['end']}"
                if key in fired:
                    continue
                hm = self._data["sections"][str(c["start"])]


                # 实际只剩 10 分钟，却写成"还有20分钟"），那就成了假话。
                mins_left = max(1, int(round((start_ts - now) / 60.0)))
                msg = _class_reminder_text(
                    mins_left, self._display_name(c), hm, c["location"])
                result.append((day_key, key, msg))
        return result

    def _load_fired(self) -> Dict[str, List[str]]:
        try:
            with open(self.fired_path, encoding="utf-8") as fh:
                return json.load(fh) or {}
        except (OSError, ValueError):
            return {}

    def mark_fired(self, day_key: str, key: str) -> None:
        data = self._load_fired()
        data = {day_key: sorted(set(data.get(day_key, []) + [key]))}
        self.fired_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.fired_path.with_suffix(".tmp")
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False)
        tmp.replace(self.fired_path)

    # ---------- 写接口：让主 Agent 能自己改课表 ----------

    def save(self) -> None:
        """原子写回课表文件（先写 tmp 再 replace，断电不会留半截 JSON）。
"""
        tmp = self.json_path.with_suffix(".json.tmp")
        tmp.write_text(
            json.dumps(self._data, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8")
        tmp.replace(self.json_path)

    def set_block(self, block: str, start: str = "",
                  end: str = "") -> tuple[bool, str]:
        """改一个课块的上课/下课时间。block 形如 "3-4"。
"""
        key = str(block).strip().replace("－", "-").replace("—", "-")
        blocks = self._data.get("blocks") or {}
        if key not in blocks:
            have = "、".join(blocks) or "无"
            return False, f"没有 {key} 这个课块。现有块：{have}"
        blk = blocks[key]
        if start:
            if not _valid_hm(start):
                return False, "上课时间要写成 HH:MM，例如 09:45。"
            blk["start"] = str(start).strip()
        if end:
            if not _valid_hm(end):
                return False, "下课时间要写成 HH:MM，例如 11:25。"
            blk["end"] = str(end).strip()
        if not (start or end):
            return False, "没给新时间。"
        try:
            lo = int(key.split("-")[0])
            self._data["sections"][str(lo)] = blk["start"]
        except (ValueError, IndexError, KeyError):
            pass
        self.save()
        return True, f"{key} 节现在是 {blk['start']}-{blk['end']}。"

    def _match_courses(self, name: str) -> List[Dict[str, Any]]:
        key = str(name or "").strip()
        if not key:
            return []
        exact = [c for c in self._data.get("courses", [])
                 if key in (c.get("name", ""), c.get("short", ""))]
        if exact:
            return exact
        return [c for c in self._data.get("courses", [])
                if key in c.get("name", "") or key in c.get("short", "")]

    def update_course(self, name: str, weekday: int = 0, start: int = 0,
                      end: int = 0, location: str = "", parity: str = "",
                      week_range: str = "") -> tuple[bool, str]:
        """改一门课的时间/地点/周次/单双周；只写传入的字段。
"""
        rows = self._match_courses(name)
        if not rows:
            return False, f"课表里没有「{name}」。"
        target = None
        if weekday:
            target = next((c for c in rows
                           if int(c["weekday"]) == int(weekday)), None)
            if target is None:
                got = "；".join(f"周{c['weekday']}第{c['start']}-{c['end']}节"
                                for c in rows)
                return False, f"「{name}」没有周{weekday}的课。现有：{got}"
        elif len(rows) > 1:
            got = "；".join(f"周{c['weekday']}第{c['start']}-{c['end']}节"
                            for c in rows)
            return False, f"「{name}」有 {len(rows)} 条，要改哪条？{got}"
        else:
            target = rows[0]
        if start:
            target["start"] = int(start)
        if end:
            target["end"] = int(end)
        if location:
            target["location"] = str(location).strip()
        if parity:
            if str(parity).strip() not in ("all", "even", "odd"):
                return False, "单双周只能是 all / even / odd。"
            target["parity"] = str(parity).strip()
        if week_range:
            try:
                lo, hi = (int(x) for x in str(week_range).split("-"))
            except ValueError:
                return False, "周次范围要写成 1-12。"
            target["week_range"] = [lo, hi]
        if int(target["start"]) > int(target["end"]):
            return False, "开始节不能大于结束节。"
        self.save()
        lo_w, hi_w = target["week_range"]
        return True, (f"{self._display_name(target)} 周{target['weekday']} "
                      f"第{target['start']}-{target['end']}节"
                      f"（{target['location']}，{target.get('parity', 'all')}，"
                      f"第{lo_w}-{hi_w}周）已更新。")
