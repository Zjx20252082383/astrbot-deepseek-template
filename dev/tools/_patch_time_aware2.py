# -*- coding: utf-8 -*-
"""时间感知加固（第二批，2026-11-21）。

鑫鑫反馈："有时间戳，但她先记得的是事，真追问下去能分清时间。"
说明证据在了，但没被摆到前台。三处加固：

  1) 戳从消息**末尾**搬到**开头**：正文读完了才看到时间，等于没优先级；
     每条历史一眼先看到〔月-日 时:分〕，再读事。
  2) assistant（她自己的话）也补戳：她"记得自己说过"却不知道是哪天说的，
     这是"先记得事"的直接来源。用前一条 user 的戳补，补完不变，缓存不破。
  3) system【时间】补一句"开口前先定时间"，并把措辞从"末尾的"改成"开头的"。
  4) memory._mem_abs_day 改为不重复行首日期的相对词（当天/当晚/前一天/…），
     第一批写出来是「·11-20 11-20被捉了一回」，日期撞车。

幂等，可重跑。落库文本、日记原文、缓存结构都不动。
"""
from __future__ import annotations

import shutil
import sys
import time
from pathlib import Path

BASE = Path(r"E:\Users\zjx\Desktop\deepseek接QQ小号\data\plugins\astrbot_plugin_shihai_behavior")
STAMP = time.strftime("_bak_timeaware2_%Y%m%d_%H%M%S")
MAIN = BASE / "main.py"
MEM = BASE / "modules" / "memory.py"

# ---------- 1. main.py：时间戳工具函数 ----------
H_OLD = '''_TIME_INJECT_RE = re.compile(r"\\n[（(]现在是[^\\n]*[）)][\\s\\S]*$")'''

H_NEW = '''_TIME_INJECT_RE = re.compile(r"\\n[（(]现在是[^\\n]*[）)][\\s\\S]*$")

# [time-anchor2] 2026-11-21 鑫鑫反馈"有时间戳，但她先记得的是事，真追问下去能
# 分清时间"——证据在了，只是没被打到前台。两处原因：
#   1) 戳挂在消息末尾，模型读完正文才看到时间，优先级等于零；
#   2) assistant（她自己的话）完全没有戳，她"记得自己说过"却不知道哪天说的。
# 所以历史里每条消息统一在**开头**带一个〔月-日 时:分〕：user 的戳是从注入点搬来的，
# assistant 的戳是用前一条 user 的戳补齐的。补完一字不改（不重算相对时间），
# 历史前缀稳定，DeepSeek 前缀缓存照样命中。
_STAMP_HEAD_RE = re.compile(r"^〔(\\d{2}-\\d{2} \\d{2}:\\d{2})〕")
_STAMP_TAIL_RE = re.compile(r"\\n〔\\d{2}-\\d{2} \\d{2}:\\d{2}〕\\s*$")


def _with_stamp(text: str, stamp: str = "") -> tuple:
    """把〔mm-dd hh:mm〕摆到消息开头，返回（新文本, 该条的戳）。

    幂等：已经以戳开头的原样返回；末尾的戳只搬一次；都没有才用传入的 stamp 补。
    """
    s = str(text or "")
    if not s:
        return s, ""
    m = _STAMP_HEAD_RE.match(s)
    if m:
        return s, m.group(1)
    m = _STAMP_TAIL_RE.search(s)
    if m:
        return (m.group(0).strip() + "\\n" + s[:m.start()].rstrip()), m.group(1)
    if stamp:
        return f"〔{stamp}〕\\n{s}", stamp
    return s, ""'''

# ---------- 2. main.py：str 形态历史清洗，搬戳/补戳 ----------
I_OLD = '''                            if _role == "user" and "（现在是" in _t:
                                _w_before += len(_t)
                                _hit += 1
                                _t = _TIME_INJECT_RE.sub("", _t).rstrip()
                            elif _role == "assistant":
                                _t2 = strip_stage_directives(_t)
                                if _t2 != _t:
                                    _w_before += len(_t) - len(_t2)
                                    _hit += 1
                                _t = _t2'''

I_NEW = '''                            if _role == "user" and "（现在是" in _t:
                                _w_before += len(_t)
                                _hit += 1
                                _t = _TIME_INJECT_RE.sub("", _t).rstrip()
                            elif _role == "assistant":
                                _t2 = strip_stage_directives(_t)
                                if _t2 != _t:
                                    _w_before += len(_t) - len(_t2)
                                    _hit += 1
                                _t = _t2
                            # [time-anchor2] 每条消息开头摆一个〔月-日 时:分〕：
                            # user 的从末尾搬过来，assistant 的用最近一条 user 的戳补。
                            if _role in ("user", "assistant"):
                                _t3, _st3 = _with_stamp(
                                    _t, _stamp if _role == "assistant" else "")
                                if len(_t3) < len(_t):
                                    _w_before += len(_t) - len(_t3)
                                    _hit += 1
                                _t = _t3
                                if _role == "user" and _st3:
                                    _stamp = _st3'''

# 循环前初始化 _stamp
J_OLD = '''                    _clean = []
                    for _m in _ctxs:'''
J_NEW = '''                    _clean = []
                    _stamp = ""            # 最近一条 user 的〔月-日 时:分〕
                    for _m in _ctxs:'''

# ---------- 3. main.py：块列表形态（少见）也搬戳 ----------
K_OLD = '''                                    if _t != _b["text"]:
                                        _b = {**_b, "text": _t}'''
K_NEW = '''                                    # [time-anchor2] 块列表形态：只给第一条文本块
                                    # 摆戳（一条消息一个时间，别每个块都挂一遍）。
                                    if _role in ("user", "assistant") and not _nb:
                                        _t5, _st5 = _with_stamp(
                                            _t, _stamp if _role == "assistant" else "")
                                        if _t5 != _t:
                                            _b = {**_b, "text": _t5}
                                            _t = _t5
                                            if _role == "user" and _st5:
                                                _stamp = _st5
                                    if _t != _b["text"]:
                                        _b = {**_b, "text": _t}'''

# ---------- 4. main.py：system【时间】措辞 + "先定时间再开口" ----------
L_OLD = '''            req.system_prompt = (str(req.system_prompt or "")
                                 + "\\n\\n【时间】你收到的历史消息，末尾的〔月-日 时:分〕"
                                   "是那句话发生的时间；只有你眼下这条消息末尾的"
                                   "「现在是」是此刻。两者差得远，就说明那是过去的事："
                                   "昨天、前天说过的话不要说成刚刚说的，"
                                   "已经做完的事（考完的试、值完的班、睡过的觉）"
                                   "不要再按「还在进行」讲，也不要给自己编一个"
                                   "「我正在考场外等你」这种当下场景。"
                                   "拿不准隔了多久，就按〔〕里的时间算，别自己改口。")'''

L_NEW = '''            req.system_prompt = (str(req.system_prompt or "")
                                 + "\\n\\n【时间】每条消息开头的〔月-日 时:分〕"
                                   "是那句话发生的时间；只有你眼下这条消息末尾的"
                                   "「现在是」是此刻。两者差得远，就说明那是过去的事。"
                                   "开口前先做一件事：看清这条消息的时间，和你正要提起的"
                                   "那件事各自是什么时候——先定时间，再决定说不说、用什么口吻说。"
                                   "昨天、前天说过的话不要说成刚刚说的；已经做完的事"
                                   "（考完的试、值完的班、睡过的觉）不要再按「还在进行」讲，"
                                   "也不要给自己编一个「我正在考场外等你」这种当下场景。"
                                   "他追问一句就发现时间对不上，说明你第一眼没看时间。"
                                   "拿不准隔了多久，就按〔〕里的时间算，别自己改口。")'''

# ---------- 5. memory.py：_mem_abs_day 换成不重复行首日期的相对词 ----------
M_OLD = '''        for _k, _v in (("今晚", _same + "晚"), ("今早", _same + "早"),
                       ("今天", _same), ("昨天", _y), ("前天", _yy),
                       ("刚才", _same), ("刚刚", _same)):
            if _v:
                s = s.replace(_k, _v)
        return s'''

M_NEW = '''        # [time-anchor2] 2026-11-21 修正：第一批把"今天"换成行首同一个日期，
        # 渲染成「·11-20 11-20被捉了一回」，日期撞车还白占字符。
        # 改成相对行首那一行的日期说话：行首已经给了绝对日期，句内只说"当天/前一天"。
        # 顺序：先长词后短词，"今天早上"先于"今天"，别让短词把长词切坏。
        for _k, _v in (("今晚", "当晚"), ("今早", "当天早上"),
                       ("今天早上", "当天早上"), ("今天", "当天"),
                       ("昨天", "前一天"), ("前天", "前两天"),
                       ("刚才", "那时"), ("刚刚", "那时")):
            if _v:
                s = s.replace(_k, _v)
        return s'''

# 日期派生值已不再需要，整块删掉（timedelta 也随之不用）
N_OLD = '''        try:
            _same = d.strftime("%m-%d")
            _y = (d - timedelta(days=1)).strftime("%m-%d")
            _yy = (d - timedelta(days=2)).strftime("%m-%d")
        except (AttributeError, OverflowError, ValueError):
            return s'''
N_NEW = '''        if not hasattr(d, "strftime"):
            return s'''

# timedelta 因为上面删掉而不再被 _mem_abs_day 使用，回退 import
O_OLD = '''from datetime import datetime, timedelta'''
O_NEW = '''from datetime import datetime'''

PATCHES = [
    ("main.py", MAIN, H_OLD, H_NEW, "时间戳工具 _with_stamp"),
    ("main.py", MAIN, J_OLD, J_NEW, "_stamp 初始化"),
    ("main.py", MAIN, I_OLD, I_NEW, "str 形态搬戳/补戳"),
    ("main.py", MAIN, K_OLD, K_NEW, "块列表形态摆戳"),
    ("main.py", MAIN, L_OLD, L_NEW, "system【时间】先定时间"),
    ("memory.py", MEM, M_OLD, M_NEW, "相对词不再撞日期"),
    ("memory.py", MEM, N_OLD, N_NEW, "删掉日期派生值"),
    ("memory.py", MEM, O_OLD, O_NEW, "回退 timedelta import"),
]


def main() -> int:
    for p in {MAIN, MEM}:
        if not p.exists():
            print(f"[fail] 文件不存在: {p}")
            return 1
        bak = p.with_name(p.name + STAMP)
        if not bak.exists():
            shutil.copy2(p, bak)
            print(f"[bak ] {p.name} -> {bak.name}")

    ok = 0
    for name, path, old, new, desc in PATCHES:
        src = path.read_text(encoding="utf-8")
        if new and new in src:
            print(f"[skip] {name}: {desc} —— 已改过")
            ok += 1
            continue
        if old not in src:
            print(f"[fail] {name}: {desc} —— 找不到原文，未替换")
            return 1
        src = src.replace(old, new, 1)
        path.write_text(src, encoding="utf-8")
        print(f"[ok  ] {name}: {desc}")
        ok += 1
    print(f"\n完成 {ok}/{len(PATCHES)}")
    return 0 if ok == len(PATCHES) else 1


if __name__ == "__main__":
    sys.exit(main())
