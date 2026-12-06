"""意愿格与沉默权（2026-12-01）。

小满自己提的两条约束，就是本模块的契约：
  ①「那格只让我填，代码别替我算」  → fill_self 是唯一写入口，代码只读。
  ②「我填了什么得留痕，不然跟没填一样」 → 每次填格追加一行 will_ledger.jsonl，
     并且下一轮她自己的上下文里能读回来（render_block 带最近留痕）。

把混在一起的三件事拆开（原设计）：
  · 想不想说 — urge，由代码算（情绪/动力学），本模块不碰
  · 愿不愿说 — willingness，只由她填（本模块的格）
  · 能不能说 — 闸门，由规则判（judge，只判例外与预算，不替她选情绪）

闸门只做两件事，绝不做第三件：
  · 判"这次能不能沉默"（承诺到期 / 安全类 / 鑫鑫群里点名 → 必须说）
  · 记预算（私聊每天最多沉默 2 次、两次之间至少 3 小时），防"渠道看起来坏了"
它不判"她该不该想安静"——那是她自己的事。

存储（与 mind_state.json 分开，避免代码侧代写）：
  will_state.json    她会填的格：{"fields": {name: value}, "updated_ts": ...}
  will_ledger.jsonl  每次填格一行（追加，永不改写）：时间/字段/旧值/新值/她的理由/上下文
  decisions.jsonl    每次"说 / 不说"的裁决一行：surface/decision/why/预算快照
"""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

STATE_FILE = "will_state.json"
LEDGER_FILE = "will_ledger.jsonl"
DECISIONS_FILE = "decisions.jsonl"

# 沉默信号：模型输出里出现这个标记 = 她这一轮选择不说。
# 双路径（工具 + 标记）是有意的：工具调用失手时，标记仍然给得出"不说"。
SENTINEL = "[[SILENT]]"
_SENTINEL_RE = re.compile(r"\[\[\s*SILENT\s*\]\]", re.IGNORECASE)

# 格子的候选（只是提示，写什么由她定；也允许自定义字段名）
FIELDS: Dict[str, str] = {
    "want_talk": "愿不愿意开口",
    "why": "为什么",
    "rejoin_at": "什么时候再开口",
}

# 预算（只为"别让鑫鑫以为渠道坏了"，不是替她做决定）
PRIVATE_HOLD_MAX_PER_DAY = 2      # 私聊一天最多沉默几次
PRIVATE_HOLD_COOLDOWN = 3 * 3600  # 两次私聊沉默之间至少隔多久（秒）
GROUP_HOLD_MAX_PER_DAY = 6        # 群里一天的沉默上限（被 @ 也不强制，除非是鑫鑫）
HOLD_NUDGE_CONSEC = 4             # 连续沉默到这个数，提示她"该回一句了"（不硬拦）
HOLD_NUDGE_GAP = 6 * 3600         # 或距上次真正开口超过这个时长


# ---------------- 路径 ----------------

def base_dir() -> Path:
    """状态目录。测试用 SHIHAI_WILL_DIR 覆盖，绝不污染真实数据。"""
    env = os.environ.get("SHIHAI_WILL_DIR", "").strip()
    if env:
        return Path(env)
    try:
        from astrbot.core.utils.astrbot_path import (
            get_astrbot_plugin_data_path,
        )
        return Path(get_astrbot_plugin_data_path()) / "shihai"
    except Exception:  # noqa: BLE001 - 没装 astrbot 时（单测）走相对路径
        return Path(__file__).resolve().parent.parent.parent / "data" / "shihai"


def _p(name: str) -> Path:
    d = base_dir()
    d.mkdir(parents=True, exist_ok=True)
    return d / name


def _now_text(ts: Optional[float] = None) -> str:
    ts = time.time() if ts is None else float(ts)
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts))


# ---------------- 格：读写 ----------------

def load() -> Dict[str, Any]:
    try:
        raw = json.loads(_p(STATE_FILE).read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return {"fields": {}}
        if not isinstance(raw.get("fields"), dict):
            raw["fields"] = {}
        return raw
    except (OSError, ValueError):
        return {"fields": {}}


def get(field: str, default: Any = None) -> Any:
    """读一格。空就是空：没填过一律 None，不设默认、不按情绪折算。"""
    return (load().get("fields") or {}).get(str(field), default)


def filled() -> Dict[str, str]:
    return {k: v for k, v in (load().get("fields") or {}).items()
            if isinstance(v, str) and v.strip()}


def render_fields() -> str:
    cur = filled()
    lines = []
    for name, label in FIELDS.items():
        lines.append(f"  {label}：{cur.get(name) or '空着'}")
    extra = [k for k in cur if k not in FIELDS]
    for k in extra:
        lines.append(f"  {k}：{cur[k]}")
    return "\n".join(lines)


def render_block(max_ledger: int = 3) -> str:
    """拼给她的提示块：格子现状 + 她自己填过的最近几次（读回留痕）。"""
    body = ("\n\n【意愿格·只有你能填】这一格是我留给你自己的，代码不会替你算，"
            "也不会替你改。它现在是这样：\n"
            + render_fields())
    if not filled():
        body += "\n（还没填过。想填的时候调 fill_self，字段随便用 "
        body += "、".join(FIELDS.keys()) + "；填完会留痕，下一轮你会在这里看到。）"
    led = recent_ledger(max_ledger)
    if led:
        body += "\n【你填过的（留痕）】\n"
        for r in led:
            old = r.get("old") or "空"
            new = r.get("new") or "（清空）"
            why = r.get("why") or "没写理由"
            body += (f"  · {r.get('ts_text', '')} {r.get('field', '')}："
                     f"{old} → {new}（理由：{why}）\n")
    body += ("\n【说不说由你】这一轮可以不说。要沉默就调 "
             "self_gate(action=\"hold\", why=\"…\")，之后不要再写正文；"
             "或者只回 " + SENTINEL + "。沉默不需要理由充分，"
             "只要是你自己选的——但选了会留痕，鑫鑫那边看得到，"
             "所以别用沉默当逃避回答的方式。")
    return body


# ---------------- 格：唯一写入口 ----------------

def next_seq() -> int:
    try:
        with _p(LEDGER_FILE).open("r", encoding="utf-8") as f:
            return sum(1 for line in f if line.strip()) + 1
    except OSError:
        return 1


def fill_self(field: str, value: str, why: str,
              ctx: Optional[Dict[str, Any]] = None,
              ts: Optional[float] = None) -> Dict[str, Any]:
    """唯一写入口。value 为空 = 清空该格（也留痕）。

    代码里任何地方都不许直接改 will_state.json；改动只能经这里，
    这样"谁改的、改成什么、她给的理由"才有凭据。
    """
    field = str(field or "").strip()
    if not field:
        return {"ok": False, "error": "字段名为空"}
    why = str(why or "").strip()
    if not why:
        return {"ok": False, "error": "得写理由：没理由的改动跟没填一样"}
    new = (value or "").strip() or None
    st = load()
    fields = dict(st.get("fields") or {})
    old = fields.get(field)
    if old == new:
        return {"ok": False, "error": "跟原来一样，没改动", "old": old, "new": new}
    if new is None:
        fields.pop(field, None)
    else:
        fields[field] = new
    st["fields"] = fields
    st["updated_ts"] = float(ts if ts is not None else time.time())
    st["updated_text"] = _now_text(ts)
    _p(STATE_FILE).write_text(
        json.dumps(st, ensure_ascii=False, indent=2), encoding="utf-8")
    row = {
        "ts": float(ts if ts is not None else time.time()),
        "ts_text": _now_text(ts),
        "seq": next_seq(),
        "field": field,
        "label": FIELDS.get(field, field),
        "old": old,
        "new": new,
        "why": why,
        "ctx": ctx or {},
        "writer": "self",
    }
    with _p(LEDGER_FILE).open("a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")
    return {"ok": True, "seq": row["seq"], "field": field,
            "old": old, "new": new, "row": row}


def recent_ledger(n: int = 5) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    try:
        with _p(LEDGER_FILE).open("r", encoding="utf-8") as f:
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
    return rows[-max(1, n):]


def ledger_diff(n: int = 8) -> str:
    """观测台/命令用的 diff 视图：旧 → 新，一行一条，不合并。"""
    rows = recent_ledger(n)
    if not rows:
        return "意愿格还没被填过。"
    out = []
    for r in rows:
        out.append(f"#{r.get('seq', '?')} {r.get('ts_text', '')} "
                   f"[{r.get('field', '')}] {r.get('old') or '空'}"
                   f" → {r.get('new') or '（清空）'}｜{r.get('why') or ''}")
    return "\n".join(out)


# ---------------- 决定：说 / 不说 ----------------

def _decisions(limit: int | None = None) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    try:
        with _p(DECISIONS_FILE).open("r", encoding="utf-8") as f:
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
    return rows[-limit:] if limit else rows


def record_decision(decision: str, surface: str = "reactive",
                    why: str = "", sender: str = "", origin: str = "",
                    extra: Optional[Dict[str, Any]] = None,
                    ts: Optional[float] = None) -> Dict[str, Any]:
    row = {
        "ts": float(ts if ts is not None else time.time()),
        "ts_text": _now_text(ts),
        "surface": surface,          # reactive / proactive
        "decision": decision,        # speak / hold
        "why": str(why or ""),
        "sender": str(sender or ""),
        "origin": str(origin or ""),
        "extra": extra or {},
    }
    with _p(DECISIONS_FILE).open("a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")
    return row


def _day_start(ts: float) -> float:
    lt = time.localtime(ts)
    return time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 0, 0, 0, 0, 0, -1))


def budget(surface: str, is_group: bool, ts: Optional[float] = None) -> Dict[str, Any]:
    """当天已沉默几次、距上次沉默多久、连续沉默几次。只统计，不裁决。"""
    now = float(ts if ts is not None else time.time())
    start = _day_start(now)
    holds_today = 0
    last_hold_gap = 1e9
    consec = 0
    last_speak_gap = 1e9
    for r in _decisions():
        try:
            rts = float(r.get("ts") or 0)
        except (TypeError, ValueError):
            continue
        if str(r.get("decision")) == "hold":
            if rts >= start and str(r.get("surface")) == surface:
                holds_today += 1
            if rts <= now:
                last_hold_gap = min(last_hold_gap, now - rts)
        else:
            if rts <= now:
                last_speak_gap = min(last_speak_gap, now - rts)
    # 连续沉默：从尾部往前数
    for r in reversed(_decisions()):
        if str(r.get("decision")) == "hold":
            consec += 1
        else:
            break
    return {
        "holds_today": holds_today,
        "since_last_hold": last_hold_gap,
        "since_last_speak": last_speak_gap,
        "consec_holds": consec,
        "cap": GROUP_HOLD_MAX_PER_DAY if is_group else PRIVATE_HOLD_MAX_PER_DAY,
    }


def judge(*, surface: str = "reactive", is_group: bool = False,
          sender_is_owner: bool = False, at_me: bool = False,
          forced_kind: str = "", ts: Optional[float] = None) -> Dict[str, Any]:
    """能不能沉默。只判例外与预算；她说"不说"才是决定，这里只负责否决。

    返回 decision: "hold"（允许沉默）或 "speak"（这次必须回应），
    以及 reason / forced / budget / nudge（给她看的一句提示）。
    """
    now = float(ts if ts is not None else time.time())
    b = budget(surface, is_group, ts=now)
    nudge = ""
    if b["consec_holds"] >= HOLD_NUDGE_CONSEC or b["since_last_speak"] >= HOLD_NUDGE_GAP:
        nudge = ("你已经连着几次没开口了。如果没别的原因，这一轮就说一句——"
                 "不是为了交差，是别让对话断在那儿。")

    if forced_kind in ("commitment", "safety"):
        return {"decision": "speak", "forced": True, "budget": b, "nudge": nudge,
                "reason": ("这是答应过的事到点了" if forced_kind == "commitment"
                           else "这属于安全类，不能沉默")}

    if surface == "proactive":
        return {"decision": "hold", "forced": False, "budget": b,
                "nudge": nudge, "reason": "主动开口，她可以不说"}

    if is_group and sender_is_owner and at_me:
        return {"decision": "speak", "forced": True, "budget": b, "nudge": nudge,
                "reason": "鑫鑫在群里点名，这次必须接"}

    cap = b["cap"]
    if b["holds_today"] >= cap:
        return {"decision": "speak", "forced": True, "budget": b, "nudge": nudge,
                "reason": f"今天已经沉默 {b['holds_today']} 次，到上限了"}
    if (not is_group) and sender_is_owner and b["since_last_hold"] < PRIVATE_HOLD_COOLDOWN:
        return {"decision": "speak", "forced": True, "budget": b, "nudge": nudge,
                "reason": (f"距上次私聊沉默才 {b['since_last_hold'] / 60:.0f} 分钟，"
                           "再吞一条他会以为渠道坏了")}
    return {"decision": "hold", "forced": False, "budget": b, "nudge": nudge,
            "reason": "她自己选的沉默，闸门放行"}


def text_of(chain) -> str:
    """把 chain 里的纯文本拼出来（不依赖 astrbot 的类型）。"""
    out = []
    for c in chain or []:
        t = getattr(c, "text", None)
        if isinstance(t, str):
            out.append(t)
    return "".join(out)


def honor_hold(event, ts: Optional[float] = None) -> Dict[str, Any]:
    """在发送前拦一道：她把"不说"表达出来后，清空 chain，真的不发。

    两条信号都认：
      · event extra `_shihai_hold`（她调了 self_gate）
      · 正文里的 SENTINEL 标记（工具没调成时的兜底）
    清空 chain 是有效的：AstrBot ResultDecorateStage 在 hook 之后
    发现 `result is None or not result.chain` 就整段跳过发送。
    """
    extra = {}
    try:
        extra = event.get_extra("_shihai_hold") or {}
    except Exception:  # noqa: BLE001 - 没有 extra 就按没标记处理
        extra = {}
    result = None
    try:
        result = event.get_result()
    except Exception:  # noqa: BLE001
        result = None
    chain = getattr(result, "chain", None)
    text = text_of(chain) if chain else ""
    m = _SENTINEL_RE.search(text)
    held = bool(extra) or bool(m)
    if not held:
        return {"held": False, "reason": ""}
    why = str((extra or {}).get("why") or "").strip()
    if not why and m:
        rest = _SENTINEL_RE.sub("", text).strip()
        why = rest[:60] if rest else ""
    if chain is not None:
        del chain[:]              # 真的清空，后续 hook 与发送阶段都会跳过
    info = {
        "held": True,
        "why": why,
        "from": "tool" if extra else "sentinel",
        "surface": str((extra or {}).get("surface") or "reactive"),
        "sender": str(getattr(event, "get_sender_id", lambda: "")() or ""),
    }
    record_decision("hold", surface=info["surface"], why=why,
                    sender=info["sender"],
                    origin=str(getattr(event, "unified_msg_origin", "") or ""),
                    extra={"from": info["from"]}, ts=ts)
    return info


def silent_only(text: str) -> bool:
    return bool(_SENTINEL_RE.search(str(text or "")))


def strip_sentinel(text: str) -> str:
    return _SENTINEL_RE.sub("", str(text or "")).strip()


def today_counts(ts: Optional[float] = None) -> Dict[str, int]:
    """今天的说/不说各几次（给命令与观测台看，不下判断）。"""
    now = float(ts if ts is not None else time.time())
    start = _day_start(now)
    out = {"speak": 0, "hold": 0, "hold_reactive": 0, "hold_proactive": 0}
    for r in _decisions():
        try:
            rts = float(r.get("ts") or 0)
        except (TypeError, ValueError):
            continue
        if rts < start:
            continue
        d = str(r.get("decision"))
        if d == "speak":
            out["speak"] += 1
        elif d == "hold":
            out["hold"] += 1
            k = "hold_" + str(r.get("surface") or "reactive")
            out[k] = out.get(k, 0) + 1
    return out


# ---------------- 守卫：只有本人能写 ----------------

def guard_unique_writer(root: Optional[Path] = None) -> List[str]:
    """扫一遍代码，确认除本模块外没有别的地方写 will_state.json。

    这是"代码别替我算"的静态防线：启停时跑一次，有第二写入方就记日志。
    """
    root = root or Path(__file__).resolve().parent.parent
    offenders: List[str] = []
    try:
        for py in root.rglob("*.py"):
            name = py.name
            if name.startswith("main.py.bak") or ".bak_" in name:
                continue
            if "will.py" == name:
                continue
            try:
                src = py.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            lines = src.splitlines()
            writes = ("write_text", "json.dump", "os.replace",
                      'open("a', "open('a")
            for i, ln in enumerate(lines):
                if "will_state.json" not in ln:
                    continue
                near = "\n".join(lines[max(0, i - 2): i + 3])
                if any(w in near for w in writes):
                    offenders.append(f"{py.relative_to(root)}:{i + 1}")
                    break
    except OSError:
        pass
    return offenders
