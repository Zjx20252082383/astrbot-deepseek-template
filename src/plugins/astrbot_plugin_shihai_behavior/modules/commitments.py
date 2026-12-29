"""承诺账簿：把"答应了要做的事"变成可核验的对象，而不是一句话的记忆。

为什么需要它：
记忆库能召回"我说过要帮你查"，但召回是**语义相似度**驱动的——它只在你提起
相关话题时出现。生活助理的失败恰恰发生在"人没提"的时候：答应周三交的东西，
周三早上不会因为没人提起就自动冒出来。所以承诺必须与记忆分开存，
按**时间**而不是按**相似度**被看见。

数据结构刻意最小：一条承诺 = (谁答应的, 答应什么, 什么时候到期, 状态)。
不做自然语言解析——到期时间由调用方（工具/抽取）给定，解析错了比没有更糟。

存储：commitments.json（与 fact.json 同目录），list 结构，逐条 status 流转：
    open → done / missed
读接口一律按会话 tag 过滤，跨会话不串（同一个人在群里答应的事，私聊里也能
看到——这是有意设计：承诺属于"这个人"，不属于"这个场域"；但别人的承诺
绝不出现，也不脱敏泄露）。
"""
from __future__ import annotations

import hashlib
import json
import random
import re
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Dict, List, Optional

STATUS_OPEN = "open"
STATUS_DONE = "done"
STATUS_MISSED = "missed"
STATUS_CANCELLED = "cancelled"

DUE_SOON_SEC = 2 * 3600      # 2 小时内到期 → 提示"快到期"
OVERDUE_GRACE = 30 * 60      # 过期 30 分钟后才算 missed，给时差错峰留余量
END_ANCHOR_LAG_SEC = 15 * 60  # 锚在结束时：事情完了再等 15 分钟才问，别卡着点追问

# 迁移用：句子里还有相对说法 → 需要重解析；已经带 MM-DD 的算绝对说法，不再碰
_RX_REL = re.compile(
    r"(今天|明天|后天|昨天|前天|今晚|明晚|昨晚|下周|上周|本周|这周|周末|礼拜"
    r"|周[一二三四五六日天]|上午|下午|晚上|早上|中午|凌晨|傍晚|\d{1,2}\s*点)")
_RX_ABS_DATE = re.compile(r"\d{1,2}-\d{1,2}")
# 中文或数字的具体月日：重复账文案若带它，说明存的是某一次的实例日期而非周期规则。
_RX_PINNED_DATE = re.compile(r"\d{1,2}\s*月\s*\d{1,2}\s*[日号]|\d{1,2}-\d{1,2}")

_KNOWN_FIXES = {


    "cm:6707e0388854": {
        "old_start": 1795843200.0,
        "start": time.mktime((2026, 11, 29, 14, 0, 0, 0, 0, -1)),
        "end": time.mktime((2026, 11, 29, 16, 0, 0, 0, 0, -1)),
        "due_text": "11-29 周日 14:00-16:00",
    },
}
# 小满就每天都要提一句——这正是"我让他记，他每天都提醒"的来源。
BRIEF_WINDOW_SEC = 36 * 3600
# 提醒只发鑫鑫：发给承诺对象既是骚扰（对方不认识这个 bot），还可能把鑫鑫的私事
# 写进另一个人手里。任何情况下承诺提醒都不对外。
REMINDER_OWNER_ONLY = True

# 承诺/起床提醒随机文案。起床类不直接念 due_text（记录时是"明天早上7:30"这类
_WAKE_TEMPLATES = [
    "鑫鑫，到点啦，该起床咯，新的一天我陪你开始。",
    "早呀鑫鑫，睁开眼了吗？我在呢，起来吧。",
    "起床啦起床啦～被子先别赖了，今天也要好好的。",
    "鑫鑫，我来兑现承诺了，喊你起床。早安。",
    "鑫鑫醒一醒，先坐起来，再慢慢清醒。",
    "早安鑫鑫，今天的第一句话，我先说给你听。",
]
_PROMISE_TEMPLATES = [
    "鑫鑫，说好{due}要做的事，到点了——{text}。",
    "提醒一下，{text}，就是你之前说{due}那档事，我记着呢。",
    "鑫鑫，到点啦：{text}（你定的{due}），现在可以动身了。",
    "我来提醒你——{text}。{due}说的就是现在，别忘啦。",
    "鑫鑫，那桩{due}的事该办了：{text}，我陪着你。",
    "叮——{text}，时间到了（{due}），收拾一下吧。",
]

# 抽取器（v2，按"宁漏不脏"重做）：
# 相对时间是开放集——"大后天下午那个会后""下周找个时间""月底前""等我忙完这阵"
# 没有一条能被正则可靠解析。放宽 → 误记（半夜发提醒）；收紧 → 漏记（账簿是空的）。
# 所以只认**绝对时间白名单**，白名单之外一律不抽。宁可漏，不可错。
_ABSOLUTE_RX = (
    re.compile(r"明天.{0,4}\d{1,2}\s*[点时:]"),        # 明天8点 / 明天上午10点
    re.compile(r"后天.{0,4}\d{1,2}\s*[点时:]"),        # 后天3点
    re.compile(r"周[一二三四五六日天].{0,4}\d{0,2}\s*[点时:]?"),  # 周三 / 周三3点
    re.compile(r"\d{1,2}月\d{1,2}[日号].{0,4}\d{0,2}\s*[点时:]?"),  # 11月15日 / 11月15日9点

    re.compile(r"\d{1,2}\s*[:：]\s*\d{2}\s*[-~–—－至到]\s*\d{1,2}"),
    re.compile(r"\d{1,2}\s*点\s*[-~–—－至到]\s*\d{1,2}\s*点"),
)
_CUE_RX = re.compile(r"(提醒我|记得提醒|别忘了|帮我|答应|约好|回头|待会儿|晚点|明天要|后天要)")
# 正文里的时间/提示语：模型立账时往往把时间抄进 text，提醒时会念两遍。
_TIME_STRIP_RX = re.compile(
    r"(?:大后天|后天|明天|今天|明早|今晚)"
    r"|(?:\d{1,2}月\d{1,2}[日号]?)"
    r"|(?:周[一二三四五六日天]|星期[一二三四五六日天])"
    r"|(?:早上|上午|早晨|中午|下午|傍晚|晚上|凌晨|夜里)"
    r"|(?:\d{1,2}\s*[点:：]\s*\d{0,2}\s*(?:分|半)?)"
    r"|(?:提醒我|提醒一下我|叫我一下|叫一下|叫我|帮我|到时候|到点|记得|别忘了)"
)
_WEEKDAY = {"一": 0, "二": 1, "三": 2, "四": 3, "五": 4, "六": 5, "日": 6, "天": 6}


# 中文数字（钟点/分钟，0-59）：把"七点半""十点十五"折成数字
_CN_DIGIT = {"零": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
             "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}


def _cn_to_int(s: str) -> Optional[int]:
    """中文小整数（0-59）：'七'→7，'十'→10，'十二'→12，'二十'→20，'四十五'→45。
"""
    s = str(s or "").strip()
    if not s:
        return None
    if "十" in s:
        a, _, b = s.partition("十")
        tens = _CN_DIGIT.get(a, 1) if a else 1
        ones = _CN_DIGIT.get(b, 0) if b else 0
        return tens * 10 + ones
    if len(s) == 1:
        return _CN_DIGIT.get(s)
    return None


def _extract_hm(t: str) -> tuple[Optional[int], int]:
    """从时间短语提取 (小时, 分钟)；认不出钟点返回 (None, 0)。

    覆盖：7:30 / 7：30（全角冒号）、7点 / 7点半 / 7点15分、
    中文 七点半 / 十点 / 十二点十五分。历史 bug 是只认 '数字+点/时'，
"""
    # 1) 冒号格式（半角/全角）
    m = re.search(r"(\d{1,2})\s*[:：]\s*(\d{1,2})", t)
    if m:
        return int(m.group(1)), int(m.group(2))
    # 2) 阿拉伯数字 + 点/时
    m = re.search(r"(\d{1,2})\s*[点时](?:\s*半|(\d{1,2})\s*分?)?", t)
    if m:
        h = int(m.group(1))
        if m.group(0).rstrip().endswith("半"):
            return h, 30
        if m.group(2):
            return h, int(m.group(2))
        return h, 0
    # 3) 中文数字 + 点/时
    m = re.search(r"([零一二三四五六七八九十两]+)\s*[点时](?:\s*半|([零一二三四五六七八九十]+)\s*分?)?", t)
    if m:
        h = _cn_to_int(m.group(1))
        if h is not None:
            if m.group(0).rstrip().endswith("半"):
                return h, 30
            if m.group(2):
                mn = _cn_to_int(m.group(2))
                if mn is not None:
                    return h, mn
            return h, 0
    return None, 0


def parse_due_ts(text: str, now: Optional[float] = None) -> float:
    """把一句中文里的时间词折成时间戳；认不出就返回 0（不设期限）。
"""
    now_dt = datetime.fromtimestamp(float(now or time.time()))
    t = str(text or "")
    hour, minute = _extract_hm(t)
    # 时段词：决定默认钟点与上下午修正
    is_morning = bool(re.search(r"早上|早晨|上午|凌晨|清早", t))
    is_noon = "中午" in t
    is_afternoon = "下午" in t
    is_evening = bool(re.search(r"傍晚|晚上|夜里|晚间", t))
    base = now_dt
    if "大后天" in t:
        base = now_dt + timedelta(days=3)
    elif "后天" in t:
        base = now_dt + timedelta(days=2)
    elif "明早" in t:
        base, is_morning = now_dt + timedelta(days=1), True
    elif "明晚" in t:
        base, is_evening = now_dt + timedelta(days=1), True
    elif "明天" in t or "明日" in t:
        base = now_dt + timedelta(days=1)
    elif "今晚" in t:
        is_evening = True
    elif "今天" in t or "今早" in t:
        pass
    elif re.search(r"周[一二三四五六日天]", t):
        wd_ch = re.findall(r"周([一二三四五六日天])", t)[-1]
        target = _WEEKDAY[wd_ch]
        delta = (target - now_dt.weekday()) % 7
        base = now_dt + timedelta(days=delta or 7)
    elif re.search(r"\d{1,2}月\d{1,2}[日号]", t):
        mm = re.findall(r"(\d{1,2})月(\d{1,2})", t)[-1]
        try:
            base = now_dt.replace(month=int(mm[0]), day=int(mm[1]))
            if base < now_dt:
                base = base.replace(year=base.year + 1)
        except ValueError:
            return 0.0
    elif "待会" in t or "晚点" in t or "回头" in t:
        return float(now or time.time()) + 3 * 3600
    else:
        return 0.0
    # 钟点：没提取到具体数字时按时段给默认；提取到则做上下午修正
    if hour is None:
        if is_morning:
            hour = 8
        elif is_noon:
            hour = 12
        elif is_afternoon:
            hour = 15
        elif is_evening:
            hour = 20
        else:
            hour = 20
    elif is_noon and hour < 12:
        hour = 12
    elif (is_afternoon or is_evening) and hour < 12:
        hour += 12
    base = base.replace(hour=min(max(hour, 0), 23),
                        minute=min(max(minute, 0), 59),
                        second=0, microsecond=0)
    ts = base.timestamp()
    if ts < float(now or time.time()) - 3600:   # 时间词指向过去，不立期限
        return 0.0
    return ts


def _temporal():
    """拿 L0 解析器。插件包内用相对导入，单独跑脚本时退回绝对导入。
"""
    try:
        from ..temporal import resolver as _r
    except Exception:  # noqa: BLE001
        import temporal.resolver as _r
    return _r


def parse_window(text: str, now: Optional[float] = None) -> tuple[float, float, str]:
    """区间解析：返回 (start_ts, end_ts, precision)。end_ts=0 表示点事件。

    与 parse_due_ts 的分工：老接口只出起点、指向过去就返回 0，是历史包袱；
    这里出**整段区间**。'14:00–16:00' 必须落成 14:00→16:00，不能只取第一个
    14:00——体测那天就是这么错成 13:20 的。

    指向过去**且句中没有任何日期词**的仍然按"不立期限"返回 (0,0)：

"""
    t = str(text or "").strip()
    if not t:
        return 0.0, 0.0, ""
    anchor = float(now or time.time())
    r = _temporal().resolve(t, anchor=anchor, allow_point=True)
    if not r.ok:
        return 0.0, 0.0, ""
    iv = r.first
    # 只有"整段都已经过去"才算不立期限。区间还在进行中（14:00–16:00 而现在是
    # 15:14）必须照收——这正是旧代码把进行中的事判成"过去"的地方。
    ref = float(iv.end) if not iv.is_point else float(iv.start)
    if ref < anchor - 3600 and r.date_inferred:
        return 0.0, 0.0, ""
    end = 0.0 if iv.is_point else float(iv.end)
    return float(iv.start), end, str(iv.precision)


def render_due_text(start: float, end: float = 0.0, precision: str = "") -> str:
    """绝对化是为了不再让显示端靠词表猜要不要重算（main.py _due_label 那段）。
"""
    if not start:
        return ""
    lt = time.localtime(start)
    wd = "一二三四五六日"[lt.tm_wday]
    head = "%02d-%02d 周%s" % (lt.tm_mon, lt.tm_mday, wd)
    if precision == "day":
        return head + " 全天"
    if end and end > start + 1:
        le = time.localtime(end)
        if (le.tm_year, le.tm_yday) == (lt.tm_year, lt.tm_yday):
            return head + " %02d:%02d-%02d:%02d" % (
                lt.tm_hour, lt.tm_min, le.tm_hour, le.tm_min)
        return head + " %02d:%02d – %02d-%02d %02d:%02d" % (
            lt.tm_hour, lt.tm_min, le.tm_mon, le.tm_mday, le.tm_hour, le.tm_min)
    return head + " %02d:%02d" % (lt.tm_hour, lt.tm_min)


def repeat_rule_text(repeat: str, start: float, end: float = 0.0,
                     old_text: str = "") -> str:
    """重复账的时间文案：周期规则加当次钟点，不钉死某个具体日期。

    重复账滚动时只平移时间戳；若文案保留首次记账时的“11月24日”，就会出现
    “11月24日（还有 32 小时）”这种自相矛盾的注入。这里统一渲染成规则说法。
    """
    if not start or repeat not in ("weekly", "daily"):
        return ""
    lt = time.localtime(start)
    span = "%02d:%02d" % (lt.tm_hour, lt.tm_min)
    is_span = bool(end and end > start + 1)
    if is_span:
        le = time.localtime(end)
        if (le.tm_year, le.tm_yday) == (lt.tm_year, lt.tm_yday):
            span += "-%02d:%02d" % (le.tm_hour, le.tm_min)
    head = ("每周" + "一二三四五六日"[lt.tm_wday]) if repeat == "weekly" else "每天"
    # 点事件且原文是截止语气（“五点半前”）时保留“前”；整段区间不加。
    tail = "前" if (not is_span and "前" in str(old_text or "")) else ""
    return (head + " " + span + tail)[:40]


def is_absolute(text: str) -> bool:
    """白名单判定：命中任一绝对时间模式才算"有明确时间点"。
"""
    t = str(text or "")
    return any(rx.search(t) for rx in _ABSOLUTE_RX)


def extract(text: str, now: Optional[float] = None) -> Optional[tuple[str, float, str]]:
    """抽一条承诺 → (内容原文, 到期时间戳, 时间原文)。

    - 白名单外一律不抽（宁漏不脏）；
    - 提问句一律不抽（"要不要提醒我"不是答应）；
    - 时间原文一并返回：**显示用原文、调度用时间戳**，两者分离。这样即使
    解析错了，她读到的仍是"明天8点"，不会出现"显示和解析打架"。

"""
    t = str(text or "").strip()
    if len(t) < 6 or len(t) > 200:
        return None
    if not _CUE_RX.search(t) or not is_absolute(t):
        return None
    if re.search(r"(要不要|是不是|还用不用|吗[？?])", t):
        return None                       # 提问不是答应
    hit = ""
    for rx in _ABSOLUTE_RX:
        m = rx.search(t)
        if m:
            hit = m.group(0)
            break
    return t[:120], parse_due_ts(t, now), hit


@dataclass
class Commitment:
    cid: str
    tag: str                 # 承诺归属：owner / qq:<号> / group:<群号>
    text: str                # 答应的事，一句话（原文）

    # 系统里再也没有"16:00 结束"这件事：判不了结束、算不了还剩多久、
    # 也做不了冲突检测。due_ts 保留为**开始时间**（老调用方按 start 读即可）。
    due_ts: float = 0.0      # 开始戳；0 = 没有明确时间（"改天"），只做背景不催
    end_ts: float = 0.0      # 结束戳；0 = 点事件（只有开始，没有区间）
    anchor: str = "start"    # 提醒锚点：start（提前 lead 叫）/ end（结束后 lag 问）
    due_text: str = ""       # 时间原文或规范化后的绝对说法（显示用，调度不用它）
    kind: str = "plan"       # plan / promise / reminder
    status: str = STATUS_OPEN
    created_ts: float = field(default_factory=time.time)
    src: str = ""            # 来源会话（unified_msg_origin），便于追责与实验统计
    reminded_ts: float = 0.0
    repeat: str = ""         # "" 一次性 / "weekly" 每周 / "daily" 每天
    fix_note: str = ""       # 迁移/修补痕迹（哪条旧账被重新解析过、原值是什么）


class CommitmentLedger:
    def __init__(self, path: Optional[str | Path] = None):
        self.path = Path(path) if path else None
        self.items: Dict[str, Commitment] = {}
        self._load()

    # ---------- 持久化 ----------
    def _load(self) -> None:
        if not self.path or not self.path.exists():
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            rows = raw if isinstance(raw, list) else raw.get("items", [])
            for r in rows:
                if not isinstance(r, dict) or not r.get("cid"):
                    continue
                try:
                    # 只传存在且非 None 的键：老数据没有 reminded_ts 时会显式传
                    # None，把 dataclass 的默认值 0.0 覆盖成 None，后面做算术就炸
                    kw = {k: r.get(k) for k in
                          ("cid", "tag", "text", "due_ts", "end_ts", "anchor",
                           "due_text", "kind", "status", "created_ts", "src",
                           "reminded_ts", "repeat", "fix_note")}
                    kw = {k: v for k, v in kw.items() if v is not None}
                    it = Commitment(**kw)
                except TypeError:
                    continue
                self.items[it.cid] = it
        except Exception:  # noqa: BLE001 - 坏了就当空账
            self.items = {}
        self._repair_legacy()

    def _repair_legacy(self) -> None:
        """启动期一次性修补（幂等）：把相对的 due_text 解析成绝对双戳。

    两个规矩：
    1) 锚点用 created_ts，不用 now。三天前记的「明天8点」必须锚在它被说出
    的那天；用 now 的话，每重启一次日期就往后漂一天。
    并把原值写进 fix_note，便于回溯。

    known-fix 用**原值**做匹配键：改完的值不再命中，所以天然幂等。

"""
        changed = False
        for it in self.items.values():
            fix = _KNOWN_FIXES.get(it.cid)
            if fix and abs(float(it.due_ts) - fix["old_start"]) < 60:
                it.fix_note = ("known:due_ts=%.0f/%s" % (it.due_ts, it.due_text))[:80]
                it.due_ts = fix["start"]
                it.end_ts = fix["end"]
                it.due_text = fix["due_text"]
                changed = True
                continue

            if not it.due_ts:
                continue
            txt = (it.due_text or "").strip()
            # 重复账里若钉着首次记账的具体日期（“周二（11月24日）…”），时间戳
            # 每周滚动后文案会和倒计时打架；启动时改回“每周二 HH:MM”规则说法。
            # 已经是周期模板（不含具体月日）的重复账仍走下面的跳过逻辑，原样保留。
            if (it.repeat in ("weekly", "daily")
                    and it.status == STATUS_OPEN
                    and _RX_PINNED_DATE.search(txt)):
                rule = repeat_rule_text(it.repeat, it.due_ts, it.end_ts, txt)
                if rule and rule != txt:
                    it.fix_note = ("repeat-text:%s→%s" % (txt[:12], rule))[:80]
                    it.due_text = rule
                    changed = True
                continue
            if (not txt or _RX_ABS_DATE.search(txt) or not _RX_REL.search(txt)
                    or it.repeat or it.status != STATUS_OPEN):
                # 已经是绝对说法（带 MM-DD）就不碰；「每周二晚17:30」这类
                # 是模板不是实例，绝对化会把规则钉死成某一天，必须原样留着。
                continue
            try:
                st, en, prec = parse_window(txt, it.created_ts or it.due_ts)
            except Exception:  # noqa: BLE001
                continue
            if not st:
                continue
            note = ""
            if abs(st - float(it.due_ts)) > 60 or en > 0:
                note = "reparse:%s→%s" % (txt[:14], render_due_text(st, en, prec))
                it.due_ts = st
                it.end_ts = en
            # 值对得上也要把文本绝对化：相对说法留在库里，改天念出来就是错的


            # 判据：提醒时刻比到期时刻早了 4 小时以上 → 不是正常的 lead 提醒，
            # 一定是时间被改过，清掉让它重新排队。
            if (it.reminded_ts and it.due_ts and float(it.due_ts) > time.time()
                    and float(it.reminded_ts) < float(it.due_ts) - 4 * 3600):
                note = (note + "；" if note else "") + "重置提醒:%.0f" % float(it.reminded_ts)
                it.reminded_ts = 0.0
            it.due_text = render_due_text(it.due_ts, it.end_ts, prec)[:40]
            it.fix_note = note[:80] if note else it.fix_note
            changed = True
        # 单独一遍：不管 due_text 已经是绝对说法还是刚被重解析，只要这条 open 账


        # 只在**还没到点**时才重新排队：事情已经过了再补一句"到点了"是打扰，
        # 那种交给 sweep 记成 missed，别在晚上八点喊人去做下午两点的体测。
        _now = time.time()
        for it in self.items.values():
            if (it.status == STATUS_OPEN and it.reminded_ts and it.due_ts
                    and float(it.due_ts) > _now
                    and float(it.reminded_ts) < float(it.due_ts) - 4 * 3600):
                it.fix_note = (((it.fix_note + "；") if it.fix_note else "")
                               + "重置提前提醒:%.0f" % float(it.reminded_ts))[:80]
                it.reminded_ts = 0.0
                changed = True
        if changed:
            self.save()

    def save(self) -> None:
        if not self.path:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(
                json.dumps([asdict(x) for x in self.items.values()],
                           ensure_ascii=False, indent=1),
                encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass

    # ---------- 写 ----------
    def add(self, tag: str, text: str, due_ts: float = 0.0,
            kind: str = "plan", src: str = "", due_text: str = "",
            repeat: str = "", end_ts: float = 0.0, anchor: str = "start",
            save: bool = True) -> str:
        t = str(text or "").strip()
        if not t:
            return ""
        seed = f"{tag}|{t}|{float(due_ts or 0):.0f}"
        rep = str(repeat or "").strip()
        if rep not in ("weekly", "daily"):
            rep = ""
        cid = "cm:" + hashlib.sha1(seed.encode("utf-8")).hexdigest()[:12]
        ae = "end" if str(anchor or "").strip() == "end" else "start"
        if cid in self.items:
            self.items[cid].status = STATUS_OPEN
            self.items[cid].due_ts = float(due_ts or self.items[cid].due_ts)
            if end_ts:
                # 老调用方（extract 那条窄口）只给起点；不能把已记下的结束戳抹掉
                self.items[cid].end_ts = float(end_ts)
            self.items[cid].anchor = ae
            # 同一件事被重新答应一次 → 算新的一次，允许再提醒
            self.items[cid].reminded_ts = 0.0
            if due_text:
                self.items[cid].due_text = str(due_text)[:40]
            if rep:
                self.items[cid].repeat = rep
        else:
            self.items[cid] = Commitment(
                cid=cid, tag=str(tag or "owner"), text=t[:120],
                due_ts=float(due_ts or 0.0), end_ts=float(end_ts or 0.0),
                anchor=ae, due_text=str(due_text or "")[:40],
                kind=str(kind or "plan"), src=str(src or ""), repeat=rep)
        if save:
            self.save()
        return cid

    def mark(self, cid: str, status: str, save: bool = True) -> bool:
        it = self.items.get(str(cid))
        if not it:
            return False
        it.status = status
        if save:
            self.save()
        return True

    def mark_done(self, cid: str) -> bool:
        return self.mark(cid, STATUS_DONE)


    def list_rows(self, tag: str, include_closed: bool = False,
                  now: Optional[float] = None) -> List[Commitment]:
        """给工具用的清单：按时间紧的在前，未指定时间的排最后。
"""
        now = float(now or time.time())
        rows = [x for x in self.items.values()
                if self._visible(x.tag, str(tag or "owner"))]
        if not include_closed:
            rows = [x for x in rows if x.status == STATUS_OPEN]
        return sorted(rows, key=lambda x: (x.due_ts or now + 1e9, x.created_ts))

    def find(self, tag: str, key: str,
             include_closed: bool = False) -> List[Commitment]:
        """按编号（全量或后缀）或正文关键词找账。编号优先，避免短键乱撞。
"""
        k = str(key or "").strip()
        if not k:
            return []
        rows = self.list_rows(tag, include_closed)
        hit = [x for x in rows
               if x.cid == k or x.cid.split(":")[-1].startswith(k)]
        if hit:
            return hit
        kl = k.lower()
        return [x for x in rows if kl in x.text.lower()]

    def revise(self, cid: str, text: str = "", when: str = "") -> tuple[bool, str]:
        """改一条账：换说法、改时间。时间仍只认绝对时间白名单。
"""
        it = self.items.get(str(cid))
        if not it:
            return False, "没找到这条账。"
        done = False
        body = str(text or "").strip()
        if body:
            it.text = body[:120]
            done = True
        w = str(when or "").strip()
        if w:
            if not is_absolute(w):
                return False, "时间我拿不准，说成「明天8点」「周三下午三点」这种我才敢改。"
            ts = parse_due_ts(w, time.time())
            if not ts:
                return False, "这个时间我算不出来，换个说法吧。"
            it.due_ts = float(ts)
            it.due_text = w[:40]
            it.reminded_ts = 0.0   # 改了时间就允许再提醒一次
            done = True
        if not done:
            return False, "要改什么你还没说——换说法放进 text，改时间放进 when。"
        self.save()
        return True, "改好了：%s%s" % (it.text, ("｜" + it.due_text) if it.due_text else "")

    def remove(self, cid: str, hard: bool = False) -> bool:
        """删一条账。默认软删（status=cancelled，留痕可追），hard=True 才真删。
"""
        key = str(cid)
        it = self.items.get(key)
        if not it:
            return False
        if hard:
            del self.items[key]
            self.save()
            return True
        if it.status != STATUS_CANCELLED:
            it.status = STATUS_CANCELLED
            self.save()
        return True
    def cancel_by_text(self, tag: str, keyword: str) -> list[str]:
        """按关键词模糊匹配 open 条目并取消，返回被取消的原文列表。

    不区分大小写，子串匹配。命中多条全撤（同一件事重复立账的情况）。

"""
        removed: list[str] = []
        kw = str(keyword or "").strip()
        if not kw:
            return removed
        for cid, item in list(self.items.items()):
            if item.status != STATUS_OPEN:
                continue
            if item.tag != tag:
                continue
            if kw in item.text:
                item.status = STATUS_CANCELLED
                removed.append(item.text)
        if removed:
            self.save()
        return removed

    # ---------- 读 ----------
    def open_items(self, tag: str, now: Optional[float] = None) -> List[Commitment]:
        now = float(now or time.time())
        rows = [x for x in self.items.values()
                if x.status == STATUS_OPEN and self._visible(x.tag, str(tag or "owner"))]
        return sorted(rows, key=lambda x: (x.due_ts or now + 1e9, x.created_ts))

    @staticmethod
    def _visible(item_tag: str, viewer: str) -> bool:
        """承诺按**归属人**隔离，不外泄：owner 层只给 owner 自己看。

    与记忆层的 w 门控不同——记忆可以按亲密度分享片段，承诺不行：
    "我答应过鑫鑫什么"一旦出现在别人的会话里，既尴尬又解释了不该解释的事。
    所以这里不分档，只有自己的看得见。

"""
        it, vw = str(item_tag or "owner"), str(viewer or "owner")
        return it == vw

    def due_soon(self, tag: str, within: float = DUE_SOON_SEC,
                 now: Optional[float] = None) -> List[Commitment]:
        now = float(now or time.time())
        return [x for x in self.open_items(tag, now)
                if x.due_ts and now <= x.due_ts <= now + within]

    def overdue(self, tag: str, now: Optional[float] = None) -> List[Commitment]:
        """过期判定看**结束**：14:00–16:00 的事，15:00 不该算过期。
"""
        now = float(now or time.time())
        return [x for x in self.open_items(tag, now)
                if (x.end_ts or x.due_ts) and (x.end_ts or x.due_ts) < now - OVERDUE_GRACE]

    def sweep(self, now: Optional[float] = None) -> int:
        """看门狗调用：把过期很久的 open 标成 missed，避免账簿无限膨胀。
"""
        now = float(now or time.time())
        n = 0
        for x in self.items.values():
            ref = x.end_ts or x.due_ts
            if (x.status == STATUS_OPEN and ref and not x.repeat
                    and ref < now - 24 * 3600):
                x.status = STATUS_MISSED
                n += 1
        if n:
            self.save()
        return n

    def brief(self, tag: str, now: Optional[float] = None, max_n: int = 3) -> str:
        """给注入用的一句话清单：只列还没到期的，过期/已取消的不出现。
"""
        now = float(now or time.time())
        rows = self.open_items(tag, now)
        # 过期的不再提（已经过了的事，翻出来说只会烦）；太远的也不提。

        # 挂在上下文里。现在只列 BRIEF_WINDOW_SEC 内到期的账。
        rows = [x for x in rows
                if not x.due_ts or 0 < (x.due_ts - now) <= BRIEF_WINDOW_SEC]
        if not rows:
            return ""
        # 注入给模型的清单也要剥掉“我不催/提他一句”这类口述指令壳，
        # 否则模型容易把记账时的元话语当成事项本身继续复述。原始账不改。
        try:
            from .agenda_check import display_text, strip_trailing_time_paren
        except ImportError:  # 单文件脚本直接加载本模块时没有包上下文
            from agenda_check import display_text, strip_trailing_time_paren

        lines = []
        for x in rows[: max(1, int(max_n))]:
            text = display_text(x.text)
            if x.due_ts:
                text = strip_trailing_time_paren(text)
                left = x.due_ts - now
                if left < 3600:
                    when = "还有 %d 分钟" % max(1, int(left // 60))
                elif left < 48 * 3600:
                    when = "还有 %d 小时" % int(left // 3600)
                else:
                    when = "还有 %d 天" % int(left // 86400)
                spec = f"{x.due_text}，" if x.due_text else ""
                lines.append(f"- {text}（{spec}{when}）")
            else:
                lines.append(f"- {text}（没说时间）")
        return "【你答应过还没做完的事】\n" + "\n".join(lines)

    # ---------- 工具入口（鑫鑫明确要求时记账，比自动抽取可控） ----------
    def remember(self, tag: str, text: str, when: str = "",
                 src: str = "") -> tuple[bool, str]:
        """立一笔账：`remember_commitment` 工具的落点。

    与自动抽取（extract）分工：抽取是"宁漏不脏"的窄口，几乎不命中；这里是
    鑫鑫明确说"帮我记着"时的宽口，但仍**只认绝对时间白名单**——因为提醒
    的准点能力来自时间戳，判不准就不该答应"到点叫你"。
    返回 (是否成功, 一句话说明)，由工具原样回给模型。

"""
        body = str(text or "").strip()
        if not body:
            return False, "要记的事还是空的，你先把事情说出来我再记。"
        if str(tag or "owner") != "owner":
            # 这本账只装鑫鑫自己的事：别人的托付记进来，日后必被"要不要替他
            # 联系一下"诱惑，而这正是 REMINDER_OWNER_ONLY 要挡的东西。
            return False, "这本账只记你自己答应的事，别人托的事我不往里记。"
        when_text = str(when or "").strip() or body
        if not is_absolute(when_text):
            return False, ("时间我拿不准——说成「明天8点」「周三下午三点」"
                           "「11月15日9点」这种，我才能准点到。")
        start_ts, end_ts, prec = parse_window(when_text, time.time())
        if not start_ts:
            return False, "这个时间我算不出来，换个说法吧（比如「明天8点」）。"


        # 而显示端 _due_label 还得靠词表猜要不要重算——猜就是 bug 的温床。
        due_text = render_due_text(start_ts, end_ts, prec) or str(when or "").strip()
        # 模型常把时间又抄进正文（"早上7:30提醒我起床"），提醒时会念两遍时间
        # （"提醒你：明天早上7:30 —— 早上7:30提醒我起床"）。剔掉时间/提示语，
        # 只要还剩两个字以上就用剔过的版本；剔空了（整句只有时间）就保留原文。
        trimmed = self.strip_time(body)
        if len(trimmed) >= 2:
            body = trimmed
        self.add(tag, body, start_ts, kind="promise", src=str(src or ""),
                 due_text=(due_text or when_text)[:40], end_ts=end_ts)
        span = ""
        if end_ts and end_ts > start_ts:
            span = "（%s → %s 这一整段）" % (
                time.strftime("%H:%M", time.localtime(start_ts)),
                time.strftime("%H:%M", time.localtime(end_ts)))
        return True, (f"记下了：{due_text or when_text}{span}，{body}。"
                      f"到点我自己叫你，不用你再记着。")

    @staticmethod
    def strip_time(text: str) -> str:
        """剔掉一句话里的时间表达与提示语，只留事情本身。
"""
        s = _TIME_STRIP_RX.sub(" ", str(text or ""))
        s = re.sub(r"[\s，,。、；;：:！!？?~～]+", " ", s).strip()
        return s.strip(" ，,。、")

    @staticmethod
    def pick_due_text(text: str) -> str:
        """从一句话里只截出时间片段（"明天8点"），给 due_text 用。
"""
        for rx in _ABSOLUTE_RX:
            m = rx.search(str(text or ""))
            if m:
                return m.group(0).strip()
        return ""

    # ---------- 主动出口 ----------
    @staticmethod
    def lead_seconds(psi: Optional[Dict[str, float]] = None) -> float:
        """提醒提前量。due_h = base_due - 0.6·C。

    C（尽责性）越高，提前量越短：更贴近"到点才开口"，而不是提前很久就催。
    出厂 C=0.45 → 2.0h - 0.27h = 1.73h。下限 0.25h，免得窗口窄到扫不到。
    只动"什么时候提醒"，不动用户给的到期时间——他说明天8点，就是明天8点。

"""
        base_h = float(DUE_SOON_SEC) / 3600.0
        c = 0.45
        if psi:
            try:
                c = float(psi.get("C", 0.45))
            except (TypeError, ValueError):
                c = 0.45
        c = max(0.0, min(1.0, c))
        return max(0.25, base_h - 0.6 * c) * 3600.0

    def pending_reminders(self, now: Optional[float] = None,
                          lead: Optional[float] = None,
                          psi: Optional[Dict[str, float]] = None
                          ) -> List[Commitment]:
        """该现在提醒的条目：未提醒过、有明确时间、已进入 lead 窗口（含已过期）。

    与 due_soon 的区别是**多一个 reminded_ts 去重键**：due_soon 只问"快到期了
    吗"，它每轮都会返回同一条；这里只返回"还没提醒过的那一次"。
    lead 不传时按 psi 里的 C 现算（见 lead_seconds），C 就是大五人格的尽责性。

"""
        now = float(now or time.time())
        if lead is None:
            lead = self.lead_seconds(psi)

        rows = [x for x in self.items.values()
                if x.status == STATUS_OPEN and x.due_ts
                and not x.reminded_ts
                and now >= self._trigger_at(x, lead)]
        return sorted(rows, key=lambda x: self._trigger_at(x, lead))

    @staticmethod
    def _trigger_at(item: Commitment, lead: float) -> float:
        """提醒触发时刻。锚点显式选，不再默认"一定是开始前"。

    - anchor="start"（默认）：开始前 lead 秒叫（体测、竞赛、值班就是这类）
    - anchor="end" ：结束后 END_LAG 秒才问（「体测完了吗」属于这类，
    单戳结构下这种提醒根本表达不出来）

"""
        if item.anchor == "end" and item.end_ts:
            return float(item.end_ts) + END_ANCHOR_LAG_SEC
        return float(item.due_ts or item.end_ts or 0.0) - float(lead)

    def mark_reminded(self, cid: str, ts: Optional[float] = None,
                      save: bool = True) -> bool:
        """标记已提醒。重复账不标记，而是把 due_ts 推到下一次。
"""
        it = self.items.get(str(cid))
        if not it:
            return False
        now = float(ts or time.time())
        if it.repeat:
            step = 7 * 86400 if it.repeat == "weekly" else 86400
            nxt = float(it.due_ts or now) + step
            while nxt <= now + 60:       # 停摆很久也补齐到最近一次未来点
                nxt += step
            if it.end_ts and it.due_ts:
                it.end_ts = it.end_ts + (nxt - it.due_ts)   # 区间跟着整体平移
            it.due_ts = nxt
            # 文案跟着新时间戳走：规则账重算结果不变，钉过具体日期的旧账借此脱钩。
            rule = repeat_rule_text(it.repeat, it.due_ts, it.end_ts, it.due_text)
            if rule:
                it.due_text = rule
            it.reminded_ts = 0.0         # 下一轮还要能再提醒
        else:
            it.reminded_ts = now
        if save:
            self.save()
        return True

    def set_repeat(self, cid: str, repeat: str) -> tuple[bool, str]:
        """把一条账设成重复（weekly/daily），或传空取消重复。
"""
        it = self.items.get(str(cid))
        if not it:
            return False, "没找到这条账。"
        rep = str(repeat or "").strip()
        if rep in ("", "none", "once", "off"):
            it.repeat = ""
            self.save()
            return True, f"「{it.text}」已改成一次性。"
        if rep not in ("weekly", "daily"):
            return False, "重复只支持 weekly（每周）或 daily（每天）。"
        it.repeat = rep
        it.reminded_ts = 0.0
        self.save()
        return True, f"「{it.text}」已改成{'每周' if rep == 'weekly' else '每天'}重复。"

    @staticmethod
    def format_reminder(item: Commitment) -> str:
        """从多版本文案里随机挑一条，符合小满语气，称呼鑫鑫。

    起床类走纯早安模板（不直接念相对时间 due_text）；其它承诺把 due_text 当作

"""
        if "起床" in str(getattr(item, "text", "")):
            return random.choice(_WAKE_TEMPLATES)
        due = str(getattr(item, "due_text", "") or "").strip() or "到点"
        text = str(getattr(item, "text", "") or "").strip()
        return random.choice(_PROMISE_TEMPLATES).format(due=due, text=text)

    @staticmethod
    def guard_owner_target(target: str, owner_qid: str) -> None:
        """投递前最后一道闸：目标必须是鑫鑫私聊，否则拒绝发送。

    承诺是鑫鑫自己的账，绝不能替鑫鑫去联系任何人（REMINDER_OWNER_ONLY）。

"""
        if not REMINDER_OWNER_ONLY:
            return
        if str(owner_qid or "") not in str(target or ""):
            raise PermissionError(
                f"承诺提醒只能投递给鑫鑫（target={target!r}），已拒绝")
