# -*- coding: utf-8 -*-
"""HISTORY_SANITIZE_V1：把历史里她自己写的戳和独白也剥掉（读入侧）。

出口和落库上一批已经洗了，但"污染上下文"这条闭环还差一环：
她读到的那份历史里，assistant 行开头本来就挂着一个〔月-日 时:分〕（时间锚），
正文里又留着她自己写进去的〔11-21 12:24〕和「（他这是在提醒我……」。
她照着这两样学——以为说话要先报时间、以为心理活动该念出来。
所以读入侧必须一起剥，并且 assistant 行不再补时间锚（user 行的锚还在，
时间感不缺），她才没有"我也得写戳"的示范可抄。
"""
from pathlib import Path
import shutil
import time
import py_compile

MAIN = Path(r"E:\Users\zjx\Desktop\deepseek接QQ小号\data\plugins\astrbot_plugin_shihai_behavior\main.py")
src = MAIN.read_text(encoding="utf-8")
if "HISTORY_SANITIZE_V1" in src:
    print("已打过 HISTORY_SANITIZE_V1")
    raise SystemExit(0)

shutil.copy2(MAIN, MAIN.with_name(MAIN.name + "_bak_hsan_" + time.strftime("%Y%m%d_%H%M%S")))

# ---- A. 纯文本形态的 assistant 行
OLD_A = '''                            elif _role == "assistant":
                                _t2 = strip_stage_directives(_t)
                                if _t2 != _t:
                                    _w_before += len(_t) - len(_t2)
                                    _hit += 1
                                _t = _t2'''
NEW_A = '''                            elif _role == "assistant":
                                _t2 = strip_stage_directives(_t)
                                if _t2 != _t:
                                    _w_before += len(_t) - len(_t2)
                                    _hit += 1
                                _t = _t2
                                # HISTORY_SANITIZE_V1：历史里她自己写进正文的〔时间戳〕
                                # 和（内心独白）一并剥掉——她原本是照着这条历史学的。
                                try:
                                    from .dafeiyu_core import (
                                        sanitize_meta_lines as _san_a)
                                    _tsan = _san_a(_t)
                                except Exception:  # noqa: BLE001
                                    _tsan = _t
                                if _tsan != _t:
                                    _w_before += len(_t) - len(_tsan)
                                    _hit += 1
                                _t = _tsan if _tsan.strip() else "……"'''
assert OLD_A in src, "A 锚点没找到"
src = src.replace(OLD_A, NEW_A, 1)

# ---- B. 块列表形态的 assistant 行
OLD_B = '''                                    elif _role == "assistant":
                                        _t2 = strip_stage_directives(_t)
                                        if _t2 != _t:
                                            _w_part += len(_t) - len(_t2)
                                        _t = _t2'''
NEW_B = '''                                    elif _role == "assistant":
                                        _t2 = strip_stage_directives(_t)
                                        if _t2 != _t:
                                            _w_part += len(_t) - len(_t2)
                                        _t = _t2
                                        try:  # HISTORY_SANITIZE_V1
                                            from .dafeiyu_core import (
                                                sanitize_meta_lines as _san_b)
                                            _tsan = _san_b(_t)
                                        except Exception:  # noqa: BLE001
                                            _tsan = _t
                                        if _tsan != _t:
                                            _w_part += len(_t) - len(_tsan)
                                        _t = _tsan'''
assert OLD_B in src, "B 锚点没找到"
src = src.replace(OLD_B, NEW_B, 1)

# ---- C. 纯文本形态：assistant 不再补时间锚
OLD_C = '''                            if _role in ("user", "assistant"):
                                _t3, _st3 = _with_stamp(
                                    _t, _stamp if _role == "assistant" else "")'''
NEW_C = '''                            # HISTORY_SANITIZE_V1：只给 user 行摆时间锚。
                            # 原来 assistant 行也挂一个，等于每轮示范一次
                            # "说话先报时间"，她就照着写进正文。
                            if _role == "user":
                                _t3, _st3 = _with_stamp(_t, "")'''
assert OLD_C in src, "C 锚点没找到"
src = src.replace(OLD_C, NEW_C, 1)

# ---- D. 块列表形态：assistant 不再补时间锚
OLD_D = '''                                    if _role in ("user", "assistant") and not _nb:
                                        _t5, _st5 = _with_stamp(
                                            _t, _stamp if _role == "assistant" else "")'''
NEW_D = '''                                    if _role == "user" and not _nb:
                                        _t5, _st5 = _with_stamp(_t, "")'''
assert OLD_D in src, "D 锚点没找到"
src = src.replace(OLD_D, NEW_D, 1)

MAIN.write_text(src, encoding="utf-8", newline="\n")
py_compile.compile(str(MAIN), doraise=True)
now = MAIN.read_text(encoding="utf-8")
print("语法通过")
print("标记:", now.count("HISTORY_SANITIZE_V1"), "| 清洗调用:", now.count("_san_a(") + now.count("_san_b("))
