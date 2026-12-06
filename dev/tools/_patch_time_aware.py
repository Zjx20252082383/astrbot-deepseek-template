# -*- coding: utf-8 -*-
"""时间感知修复（2026-11-21，鑫鑫报的三个症状）。

症状：
  1. 让她发抖音，她以为他在考试、她在考场外等 —— 那是 11-02 的事，早结束了
  2. 昨晚刷的抖音，她说成"我刚刚自己刷了会抖音"
  3. 昨晚那句"马上睡"，她记成刚刚发生

病因（四处，全是代码事实）：
  A 历史里每条消息都没有时间戳。main.py 的 _TIME_INJECT_RE 从"（现在是 …）"
    剥到串尾，本意是省 token 护缓存（判断正确），但连"这句话是什么时候说的"
    一起抹掉了。模型只有眼下这一个"现在"，所有旧事被拉平到今天。
  B modules/douyin_watch.py::recent_block 写死"【刚看到的】"+ 只给 HH:MM，
    48 小时窗口内每轮都注入 —— 昨晚 23:16 刷的，今早读出来就是"我刚刷的"。
  C modules/memory.py::_mem_timeline 的时间线行是「·11-20 今天被捉了一回」，
    日记是当天写的，"今天"指 11-20，注入到 11-21 的上下文里被按字面读成今天。
  D 同一轮有两个"现在是"锚点（main.py 一个、memory.py 一个），只强调现在，
    没有任何"那条是多久以前"的信息。

改法（都是一处一处的最小改动，幂等，可重跑）：
  1. main.py 时间注入：在"（现在是 …）"**之前**写一行〔11-21 09:01〕。
     清洗正则只从"（现在是"剥到串尾，这一行会留在历史里；写入后一字不改，
     前缀缓存照样命中（全命中价，约 0.00001 元/条）。
  2. main.py system 常量追加一节【时间】：〔月-日 时:分〕是那句话发生的时间，
     只有末尾"现在是"是此刻；已结束的事别再按"还在进行"说。
  3. memory.py 时间线行：把句内写死的"今天/今晚/今早/昨天/刚才"换成那一天的日期。
  4. memory.py 时间锚：prompt 里已有"（现在是"就跳过，去掉重复。
  5. douyin_watch.py recent_block：标题改"【今天/昨天/前天 HH:MM 你自己…】"，
     隔天时明说"这是昨天的事，不是你刚刚刷的"。

不动：落库文本、日记原文、缓存结构、CTX_MAX_MSGS。
"""
from __future__ import annotations

import shutil
import sys
import time
from pathlib import Path

BASE = Path(r"E:\Users\zjx\Desktop\deepseek接QQ小号\data\plugins\astrbot_plugin_shihai_behavior")
STAMP = time.strftime("_bak_timeaware_%Y%m%d_%H%M%S")

MAIN = BASE / "main.py"
MEM = BASE / "modules" / "memory.py"
WATCH = BASE / "modules" / "douyin_watch.py"

# ---------- 1. main.py：时间戳写进历史（在"（现在是"之前） ----------
A_OLD = '''            try:
                if "（现在是 " not in str(getattr(req, "prompt", "") or ""):
                    _wd_i = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")[
                        datetime.now().weekday()]
                    req.prompt = str(getattr(req, "prompt", "") or "") + (
                        "\\n（现在是 " + time.strftime("%Y-%m-%d %H:%M ") + _wd_i + "）")
            except Exception:  # noqa: BLE001 - 时间注入失败不能打断对话
                pass'''

A_NEW = '''            try:
                _p0 = str(getattr(req, "prompt", "") or "")
                if "（现在是 " not in _p0:
                    _wd_i = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")[
                        datetime.now().weekday()]
                    # [time-anchor] 2026-11-21 鑫鑫报"时间观念乱"：只给"现在"、不给
                    # "那时"，历史里每条消息都是裸文本，昨晚那句"马上睡"和此刻说的
                    # 长得一模一样，她只能猜 —— 实测把 11-20 夜里的事说成"刚刚"、
                    # 把 11-02 早已结束的考试说成"你还在考、我在考场外等你"。
                    # 所以在「现在是」这行**之前**写一行〔月-日 时:分〕：
                    # _TIME_INJECT_RE 只从"（现在是"剥到串尾，这行会留在历史里，
                    # 而且写入后一字不改（不重算相对时间）—— 前缀缓存照样命中。
                    req.prompt = (_p0.rstrip()
                                  + "\\n〔" + time.strftime("%m-%d %H:%M") + "〕"
                                  + "\\n（现在是 " + time.strftime("%Y-%m-%d %H:%M ") + _wd_i + "）")
            except Exception:  # noqa: BLE001 - 时间注入失败不能打断对话
                pass'''

# ---------- 2. main.py：system 追加【时间】纪律（常量，不会每轮变） ----------
B_OLD = '''                                   "别编一个解释圆过去，也别笼统说「我不太懂」。")'''

B_NEW = '''                                   "别编一个解释圆过去，也别笼统说「我不太懂」。")
            # [time-anchor] 2026-11-21：硬时间戳给了她"那句是何时说的"，
            # 这里给判据——怎么把历史里的时间当回事。这两条必须成对出现，
            # 只加时间戳不加规则，她照样会把旧事说成正在发生。
            # 常量，写死在 system，不会每轮变长（前缀缓存不受影响）。
            req.system_prompt = (str(req.system_prompt or "")
                                 + "\\n\\n【时间】你收到的历史消息，末尾的〔月-日 时:分〕"
                                   "是那句话发生的时间；只有你眼下这条消息末尾的"
                                   "「现在是」是此刻。两者差得远，就说明那是过去的事："
                                   "昨天、前天说过的话不要说成刚刚说的，"
                                   "已经做完的事（考完的试、值完的班、睡过的觉）"
                                   "不要再按「还在进行」讲，也不要给自己编一个"
                                   "「我正在考场外等你」这种当下场景。"
                                   "拿不准隔了多久，就按〔〕里的时间算，别自己改口。")'''

# ---------- 3. memory.py：timedelta 依赖 ----------
C_OLD = '''from datetime import datetime'''
C_NEW = '''from datetime import datetime, timedelta'''

# ---------- 4. memory.py：时间线行内的相对词换成具体日期 ----------
E_OLD = '''            out.append((f"·{d.strftime('%m-%d')} {text}", ts, self._mem_tier_index((today - d).days)))'''
E_NEW = '''            out.append((f"·{d.strftime('%m-%d')} {self._mem_abs_day(text, d)}",
                        ts, self._mem_tier_index((today - d).days)))'''

# ---------- 5. memory.py：新增 _mem_abs_day（插在 _mem_time_anchor 之前） ----------
F_OLD = '''    @staticmethod
    def _mem_time_anchor() -> str:'''

F_NEW = '''    @staticmethod
    def _mem_abs_day(text: str, d) -> str:
        """把日记句里写死的"今天/今晚/今早/昨天/刚才"换成那一天的具体日期。

        2026-11-21（鑫鑫报"时间观念乱"）：日记是当天写的，句子里的"今天"指的是
        写日记那天。时间和日记一起注入到 11-21 的上下文里，
        「·11-20 今天被捉了一回」就被按字面读成今天发生的事，
        于是她把昨晚的事讲成刚刚。只改**注入侧**的文本，日记落库原文不动。
        先长词后短词，避免"今晚"被"今天"的替换切坏。
        """
        s = str(text or "")
        if not s:
            return s
        try:
            _same = d.strftime("%m-%d")
            _y = (d - timedelta(days=1)).strftime("%m-%d")
            _yy = (d - timedelta(days=2)).strftime("%m-%d")
        except (AttributeError, OverflowError, ValueError):
            return s
        for _k, _v in (("今晚", _same + "晚"), ("今早", _same + "早"),
                       ("今天", _same), ("昨天", _y), ("前天", _yy),
                       ("刚才", _same), ("刚刚", _same)):
            if _v:
                s = s.replace(_k, _v)
        return s

    @staticmethod
    def _mem_time_anchor() -> str:'''

# ---------- 6. memory.py：时间锚去重 ----------
D_OLD = '''            _anchor = self._mem_time_anchor()
            if _anchor:
                parts.append(_anchor)'''

D_NEW = '''            _anchor = self._mem_time_anchor()
            # [time-anchor] 2026-11-21：main.py 已经在 req.prompt 里给过时间锚，
            # 同一轮再叠一个「现在是」会让她把时间当口头禅（"现在是上午…"），
            # 也白占约 30 字符。已经有了就跳过。
            if _anchor and "（现在是" not in str(getattr(req, "prompt", "") or ""):
                parts.append(_anchor)'''

# ---------- 7. douyin_watch.py：recent_block 措辞与日期 ----------
G_OLD = '''    when = datetime.fromtimestamp(at).strftime("%H:%M")
    what = "搜了一遍抖音" if str(last.get("kind")) == "search" else "刷了一遍抖音推荐页"
    return (f"\\n【刚看到的】{when} 你自己{what}，屏幕上这些视频："
            f"{body}。"
            "这是他不在的时候发生的事，别当成他说的；想接着聊就用一句，不想聊就放着。")'''

G_NEW = '''    when = datetime.fromtimestamp(at).strftime("%H:%M")
    what = "搜了一遍抖音" if str(last.get("kind")) == "search" else "刷了一遍抖音推荐页"
    # [time-anchor] 2026-11-21（鑫鑫报：昨晚刷的说成"刚刚刷了会抖音"）：
    # 原来标题写死「【刚看到的】23:16」，48 小时窗口内每轮都注入，
    # 昨晚 23:16 刷的，今早读出来就是"我刚才刷的"。
    # 改成按自然日算的相对日期，隔天时明说不是刚刚；同一天才允许用"刚才"的口气。
    try:
        _dd = (datetime.now().date() - datetime.fromtimestamp(at).date()).days
    except (TypeError, ValueError, OSError):
        _dd = 0
    if _dd <= 0:
        rel = "今天"
        not_now = ""
    elif _dd == 1:
        rel = "昨天"
        not_now = "（这是昨晚的事，不是你刚刚刷的——别说成『我刚刷了会抖音』）"
    elif _dd == 2:
        rel = "前天"
        not_now = "（这是前天的事，不是你刚刚刷的）"
    else:
        rel = f"{_dd}天前"
        not_now = f"（这是{_dd}天前的事，不是你刚刚刷的）"
    return (f"\\n【{rel} {when} 你自己{what}】屏幕上这些视频："
            f"{body}。"
            f"{not_now}"
            "这是他不在的时候发生的事，别当成他说的；想接着聊就用一句，不想聊就放着。")'''


PATCHES = [
    ("main.py", MAIN, A_OLD, A_NEW, "时间戳写进历史"),
    ("main.py", MAIN, B_OLD, B_NEW, "system 追加【时间】纪律"),
    ("memory.py", MEM, C_OLD, C_NEW, "timedelta 依赖"),
    ("memory.py", MEM, D_OLD, D_NEW, "时间锚去重"),
    ("memory.py", MEM, E_OLD, E_NEW, "时间线行改用绝对日期"),
    ("memory.py", MEM, F_OLD, F_NEW, "新增 _mem_abs_day"),
    ("douyin_watch.py", WATCH, G_OLD, G_NEW, "recent_block 措辞与日期"),
]


def main() -> int:
    files = {MAIN, MEM, WATCH}
    for p in files:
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
