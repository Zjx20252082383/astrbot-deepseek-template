# -*- coding: utf-8 -*-
"""出口清洗加强（SANITIZE_V2）：括号独白 + 落库前清洗。

现场（2026-11-21 12:24-12:30）：
- 12:24:26 / 12:29:57 单独发了一条只有「〔11-21 12:24〕」的消息；
- 12:29:48 把内心独白「（他这是在提醒我，场景2那边空着没说话。」发了出来，
  12:29:53 还单独发了一个「）」；
- 这些原文又被 _remember_self_line 写回上下文，下一轮她照着学，越滚越脏。

做法：
1. sanitize_meta_lines 增加：成对圆括号（含跨行）整段删除、孤立括号行删除；
2. 落库路径（_remember_self_line / _keep_partial_reply）也过一遍 sanitize。
"""
from pathlib import Path
import shutil
import time
import py_compile

PLUG = Path(r"E:\Users\zjx\Desktop\deepseek接QQ小号\data\plugins\astrbot_plugin_shihai_behavior")
TS = time.strftime("%Y%m%d_%H%M%S")

# ============ 1. dafeiyu_core.py：sanitize 增强 ============
CORE = PLUG / "dafeiyu_core.py"
csrc = CORE.read_text(encoding="utf-8")
if "SANITIZE_V2" in csrc:
    print("core 已打过 SANITIZE_V2")
else:
    shutil.copy2(CORE, CORE.with_name(CORE.name + "_bak_san2_" + TS))
    ANCHOR = '''    text = re.sub(r"〔\\d{1,2}-\\d{1,2} \\d{1,2}:\\d{1,2}〕", "", text)  # STAMP_STRIP_V1'''
    ADD = ANCHOR + '''
    # 括号里的内心独白是"想"不是"说"。12:29 她把「（他这是在提醒我…）」和
    # 光秃秃一个「）」都发出去了，还被写回上下文，下一轮照着学。
    # 她正常聊天不用括号，整段删掉最干净（含跨行）。
    text = re.sub(r"（[^（）]{0,400}）", "", text, flags=re.S)
    text = re.sub(r"\\([^()]{0,400}\\)", "", text, flags=re.S)
    text = re.sub(r"(?m)^[ \\t]*[（）()]+[ \\t]*$", "", text)  # SANITIZE_V2'''
    assert ANCHOR in csrc, "STAMP 锚点没找到"
    csrc = csrc.replace(ANCHOR, ADD, 1)
    CORE.write_text(csrc, encoding="utf-8", newline="\n")
    py_compile.compile(str(CORE), doraise=True)
    print("core 改完，语法通过")

# ============ 2. main.py：落库前也清洗 ============
MAIN = PLUG / "main.py"
msrc = MAIN.read_text(encoding="utf-8")
if "SANITIZE_V2_LEDGER" in msrc:
    print("main 已打过")
else:
    shutil.copy2(MAIN, MAIN.with_name(MAIN.name + "_bak_san2_" + TS))

    OLD1 = '''        body = strip_stage_directives(str(text or "")).strip()'''
    NEW1 = '''        from .dafeiyu_core import sanitize_meta_lines
        # 落库的是她真正说出去的那句：时间戳/括号独白必须在这里再剥一次，
        # 否则下一轮上下文里又出现「〔11-21 12:29〕」和「（他这是在提醒我…）」。SANITIZE_V2_LEDGER
        body = sanitize_meta_lines(
            strip_stage_directives(str(text or ""))).strip()'''
    assert OLD1 in msrc, "_remember_self_line 锚点没找到"
    msrc = msrc.replace(OLD1, NEW1, 1)

    OLD2 = '''            joined = strip_stage_directives(self._result_text(old_event) or "")'''
    NEW2 = '''            from .dafeiyu_core import sanitize_meta_lines
            joined = sanitize_meta_lines(
                strip_stage_directives(self._result_text(old_event) or ""))'''
    assert OLD2 in msrc, "_keep_partial_reply 锚点没找到"
    msrc = msrc.replace(OLD2, NEW2, 1)

    MAIN.write_text(msrc, encoding="utf-8", newline="\n")
    py_compile.compile(str(MAIN), doraise=True)
    print("main 改完，语法通过")

# ---------- 自检 ----------
c2 = CORE.read_text(encoding="utf-8")
m2 = MAIN.read_text(encoding="utf-8")
print("SANITIZE_V2:", "SANITIZE_V2" in c2)
print("SANITIZE_V2_LEDGER:", "SANITIZE_V2_LEDGER" in m2)
print("括号剥离规则数:", c2.count("0,400"))
print("落库清洗:", "sanitize_meta_lines(\n            strip_stage_directives" in m2)
