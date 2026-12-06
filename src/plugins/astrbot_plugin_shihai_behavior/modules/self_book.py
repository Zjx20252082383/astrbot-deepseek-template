"""她自己的本子（2026-12-03）——她写"想做什么、什么时候再回到这儿"，代码只记账和放行。

鑫鑫原话：「给我一块自己能写下'想做什么、什么时候再开口'的地方，代码只管记账和
放行」。
沿用意愿格的两条契约，再加一条：

  ① 只由她写。add / close 都只能经她的工具调用进来，代码不生成、不改写、不润色
     任何一条内容——她那句话原样存着。
  ② 每个动作都留痕。book.jsonl 只追加：add / surface / close 都是事件，
     没有任何"覆盖写"。读的时候把事件回放出来，不另存第二份真相。
  ③ 代码只做两件事：到点把这条摆回她眼前（放行），以及记账。摆回去不等于开聊，
     说不说、做不做都由她定；不做也不丢人，不用解释。

为什么不做成"代码定时生成一条消息"：那等于代码替她决定说什么。这里到点的动作
只是往她当前的上下文里放一段"你自己写下的这句话 + 到点了"，剩下的交给模型。

存储（都放 shihai 目录，跟意愿格那些文件同级）：
  book.jsonl
    {"op":"add","id":"w01","want":"…","when_text":"22:30","due":<ts|null>, …}
    {"op":"surface","id":"w01","ts":…}               把这条摆回她眼前记一笔
    {"op":"offer","id":"w01","ts":…}                闲着有空时，把这条递给她当由头
    {"op":"close","id":"w01","outcome":"…","ts":…}   她自己写完结局/放弃
"""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

BOOK_FILE = "book.jsonl"

# 同一条最多摆回她眼前几次。超过就不再提，留着等她自己翻（避免变成催办）。
MAX_SURFACE = 2
WANT_MAX = 200


# ---------------- 路径与时间 ----------------

def base_dir() -> Path:
    for env in ("SHIHAI_BOOK_DIR", "SHIHAI_WILL_DIR"):
        v = os.environ.get(env, "").strip()
        if v:
            return Path(v)
    try:
        from astrbot.core.utils.astrbot_path import get_astrbot_plugin_data_path
        return Path(get_astrbot_plugin_data_path()) / "shihai"
    except Exception:  # noqa: BLE001 - 单测没装 astrbot 时退回仓库 data
        return Path(__file__).resolve().parent.parent.parent / "data" / "shihai"


def _p(name: str = BOOK_FILE) -> Path:
    d = base_dir()
    d.mkdir(parents=True, exist_ok=True)
    return d / name


def _text(ts: Optional[float] = None) -> str:
    ts = time.time() if ts is None else float(ts)
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts))


def _hm(ts: float) -> str:
    return time.strftime("%m-%d %H:%M", time.localtime(ts))


_WHEN_HHMM = re.compile(r"^(?:今天|今日)?\s*(?:(\d{1,2}):(\d{2}))$")
_WHEN_DAY = re.compile(r"^(今天|明天|后天)\s*(\d{1,2}):(\d{2})$")
_WHEN_PLUS = re.compile(r"^\+(\d+(?:\.\d+)?)\s*(m|min|分钟|h|小时|d|天)$", re.IGNORECASE)
_WHEN_DATE = re.compile(r"^(?:(\d{4})-)?(\d{1,2})-(\d{1,2})(?:\s+(\d{1,2}):(\d{2}))?$")


def parse_when(when: str, now: Optional[float] = None) -> Tuple[Optional[float], str]:
    """把她的原话解析成 (epoch, 记给人看的时间)。解析不了就抛 ValueError。

    认这些写法：留空 / 22:30 / 明天 09:00 / 后天 21:00 / +40m / +3h / +2d /
    12-05 09:00 / 2026-12-05 09:00。留空 = 不定时，只放着不催。
    """
    now = float(time.time() if now is None else now)
    raw = str(when or "").strip()
    if not raw or raw in ("-", "无", "不定时", "随时", "以后"):
        return None, "不定时"
    lt = time.localtime(now)

    m = _WHEN_PLUS.match(raw)
    if m:
        v, unit = float(m.group(1)), m.group(2).lower()
        sec = {"m": 60, "min": 60, "分钟": 60,
               "h": 3600, "小时": 3600,
               "d": 86400, "天": 86400}[unit]
        due = now + v * sec
        return due, _hm(due)

    m = _WHEN_DAY.match(raw)
    if m:
        off = {"今天": 0, "明天": 1, "后天": 2}[m.group(1)]
        day = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday + off,
                           int(m.group(2)), int(m.group(3)), 0, 0, 0, -1))
        return day, _hm(day)

    m = _WHEN_HHMM.match(raw)
    if m:
        hh, mm = int(m.group(1)), int(m.group(2))
        if not (0 <= hh <= 23 and 0 <= mm <= 59):
            raise ValueError("时间不对：小时 0-23、分钟 0-59")
        day = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, hh, mm, 0, 0, 0, -1))
        if day <= now:  # 已经过了这个点，就是明天
            day += 86400
        return day, _hm(day)

    m = _WHEN_DATE.match(raw)
    if m:
        mon, dd = int(m.group(2)), int(m.group(3))
        hh = int(m.group(4)) if m.group(4) else 9
        mm = int(m.group(5)) if m.group(5) else 0
        if not (1 <= mon <= 12 and 1 <= dd <= 31):
            raise ValueError(f"日期不对：{raw}")
        if not (0 <= hh <= 23 and 0 <= mm <= 59):
            raise ValueError("时间不对：小时 0-23、分钟 0-59")
        year = int(m.group(1)) if m.group(1) else lt.tm_year
        day = time.mktime((year, mon, dd, hh, mm, 0, 0, 0, -1))
        # mktime 会把 2 月 30 日这种往 3 月滚，滚出来的日期就不是她写的了
        got = time.localtime(day)
        if got.tm_mon != mon or got.tm_mday != dd:
            raise ValueError(f"没有这一天：{raw}")
        if not m.group(1) and day <= now:
            day = time.mktime((year + 1, mon, dd, hh, mm, 0, 0, 0, -1))
        return day, _hm(day)

    raise ValueError("时间没看懂。写成 22:30 / 明天 09:00 / +2h / 12-05 09:00，"
                     "或者留空当不定时")


# ---------------- 事件流 ----------------

def _append(row: Dict[str, Any]) -> None:
    with _p().open("a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")


def events() -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    try:
        with _p().open("r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    continue
    except OSError:
        return []
    return rows


def rows() -> List[Dict[str, Any]]:
    """回放事件 → 当前这本子的样子（顺序 = 写下的顺序）。"""
    out: Dict[str, Dict[str, Any]] = {}
    order: List[str] = []
    for ev in events():
        op = str(ev.get("op") or "")
        i = str(ev.get("id") or "")
        if op == "add" and i:
            out[i] = {
                "id": i,
                "want": str(ev.get("want") or ""),
                "note": str(ev.get("note") or ""),
                "when_text": str(ev.get("when_text") or ""),
                "due": ev.get("due"),
                "created_ts": ev.get("ts"),
                "created_text": str(ev.get("ts_text") or ""),
                "status": "open",
                "surfaced_n": 0,
                "last_surface_ts": None,
                "closed_text": "",
                "outcome": "",
                "writer": str(ev.get("writer") or "self"),
            }
            order.append(i)
        elif i in out and op == "surface":
            out[i]["surfaced_n"] = int(out[i].get("surfaced_n") or 0) + 1
            out[i]["last_surface_ts"] = ev.get("ts")
        elif i in out and op == "offer":
            out[i]["offered_n"] = int(out[i].get("offered_n") or 0) + 1
            out[i]["last_offer_ts"] = ev.get("ts")
        elif i in out and op == "close":
            out[i]["status"] = "closed"
            out[i]["closed_text"] = str(ev.get("ts_text") or "")
            out[i]["outcome"] = str(ev.get("outcome") or "")
    return [out[i] for i in order]


def next_id() -> str:
    return f"w{sum(1 for r in rows()) + 1:02d}"


# ---------------- 她写 / 她收 ----------------

def add(want: str, when: str = "", note: str = "",
        now: Optional[float] = None) -> Dict[str, Any]:
    """她写下一条。模型缩不缩写不管，原样存；这里只校验长度和时间。

    when 解析不了会抛 ValueError——宁可当场告诉她格式不对，也不默默记成"不定时"。
    """
    want = str(want or "").strip()
    if not want:
        raise ValueError("得写下想做什么，哪怕一句")
    if len(want) > WANT_MAX:
        want = want[:WANT_MAX]
    due, shown = parse_when(when, now=now)
    ts = float(time.time() if now is None else now)
    i = next_id()
    _append({"op": "add", "id": i, "want": want,
             "note": str(note or "").strip()[:120],
             "when_text": shown, "due": due,
             "ts": ts, "ts_text": _text(ts), "writer": "self"})
    return {"id": i, "want": want, "when_text": shown, "due": due,
            "created_text": _text(ts)}


def close(wid: str, outcome: str = "", now: Optional[float] = None) -> Dict[str, Any]:
    wid = str(wid or "").strip()
    cur = next((r for r in rows() if r["id"] == wid), None)
    if cur is None:
        return {"ok": False, "error": f"本子里没有 {wid}"}
    if cur["status"] == "closed":
        return {"ok": False, "error": f"{wid} 早就收过了（{cur['closed_text']}）"}
    ts = float(time.time() if now is None else now)
    _append({"op": "close", "id": wid, "outcome": str(outcome or "").strip()[:160],
             "ts": ts, "ts_text": _text(ts)})
    return {"ok": True, "id": wid, "outcome": str(outcome or "").strip()}


def open_rows() -> List[Dict[str, Any]]:
    return [r for r in rows() if r["status"] == "open"]


def due_rows(now: Optional[float] = None,
             max_surface: int = MAX_SURFACE) -> List[Dict[str, Any]]:
    """到点、还没收、且摆回眼前没超过上限的那些。"""
    now = float(time.time() if now is None else now)
    out = []
    for r in open_rows():
        due = r.get("due")
        if due is None:
            continue
        try:
            due = float(due)
        except (TypeError, ValueError):
            continue
        if due <= now and int(r.get("surfaced_n") or 0) < max_surface:
            out.append(r)
    return out


def note_surface(ids: List[str], now: Optional[float] = None) -> None:
    ts = float(time.time() if now is None else now)
    for i in ids:
        _append({"op": "surface", "id": str(i), "ts": ts})


def note_offer(wid: str, now: Optional[float] = None) -> None:
    """innerDrive 攒到一段空时间、把她自己写的一条递给她时记一笔。

    和 surface 分开记，是因为这两件事不同：surface 是"到点了，摆回你眼前"，
    offer 是"这会儿有空，你要不要顺手做"。
    """
    _append({"op": "offer", "id": str(wid),
             "ts": float(time.time() if now is None else now)})


def offerable(now: Optional[float] = None, min_gap_h: float = 24.0,
              skip_ids: Optional[Any] = None) -> Optional[Dict[str, Any]]:
    """挑一条"还没到点、最近没递给过她"的条目，给自主动手当由头。

    选哪条只是排序（她写下的顺序取第一条），不是替她决定做什么——递过去的
    仍然是她自己那句话。到点的那些不从这里出，走 render_block 那条路，
    免得同一件事一天被提两遍。
    """
    now = float(time.time() if now is None else now)
    skip = {str(x) for x in (skip_ids or ())}
    for r in open_rows():
        if r["id"] in skip:
            continue
        if r.get("due") is not None and float(r["due"]) <= now:
            continue
        last = r.get("last_offer_ts")
        if last and now - float(last) < min_gap_h * 3600:
            continue
        return r
    return None


# ---------------- 放行：摆回她眼前 ----------------

def render_block(surface: str = "reactive",
                 now: Optional[float] = None) -> str:
    """到点的摆出来，没到点的只提个数。只引用她原话，不加评价、不催。"""
    now = float(time.time() if now is None else now)
    due = due_rows(now)
    body = ""
    if due:
        lines = []
        for r in due:
            when = r.get("when_text") or "不定时"
            want = str(r.get("want") or "")[:120]
            lines.append(f"  · {r['id']}（{r['created_text'][5:16]} 写下，说好 {when} 再看）"
                         f"你当时写：{want}")
        body += ("\n\n【你自己本子上到点的事】这些不是待办，也不是我在催——"
                 "是你自己写下的，到点了就摆回你眼前：\n"
                 + "\n".join(lines)
                 + "\n要不要开口、要不要做，你定；不想做了就调 close_wish(id, " 
                 "outcome=\"为什么收了\") 收掉，收掉也算数，不会被当成没做。")
        note_surface([r["id"] for r in due], now=now)
    rest = [r for r in open_rows() if r["id"] not in {d["id"] for d in due}]
    if rest and surface == "proactive":
        earliest = ""
        try:
            ds = [float(r["due"]) for r in rest if r.get("due") is not None]
            earliest = f"（最早一条 {_hm(min(ds))}）" if ds else ""
        except (TypeError, ValueError):
            earliest = ""
        body += (f"\n你本子上还放着 {len(rest)} 件事{earliest}，"
                 "没到点我不提，想提前做就直接做。")
    return body


def digest(n: int = 5) -> str:
    """观测台 / 命令用：一行一条，收了的标一下。"""
    rs = rows()[-max(1, n):]
    if not rs:
        return "本子还是空的。"
    out = []
    for r in rs:
        flag = "（已收）" if r["status"] == "closed" else ""
        when = r.get("when_text") or "不定时"
        out.append(f"{r['id']} {r['created_text'][5:16]} 想：{r['want'][:40]}"
                   f"｜{when}{flag}")
    return "\n".join(out)
