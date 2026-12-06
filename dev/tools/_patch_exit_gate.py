"""把净化收成单一出口闸：dafeiyu_core 委托 + main.py 挂工具返回钩子。"""

import io
import py_compile
import shutil
import time

PLUG = r"E:\Users\zjx\Desktop\deepseek接QQ小号\data\plugins\astrbot_plugin_shihai_behavior"
CORE = PLUG + r"\dafeiyu_core.py"
MAIN = PLUG + r"\main.py"
TS = time.strftime("%Y%m%d_%H%M")

OLD_CORE = '''def sanitize_meta_lines(text: str) -> str:
    """剥离模型漏出的系统指令行/思考块。文本出口与语音 TTS 出口共用。"""
    if not text:
        return text
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S | re.I)'''

NEW_CORE = '''def sanitize_meta_lines(text: str) -> str:
    """保留的旧入口：实现已收归 exit_gate.gate_text（报告第 10 章单一出口闸）。

    历史上本文件与 sanitize.py 各存一份规则，改一处漏一处；现在这里只是转发，
    规则只存在于 exit_gate / sanitize 一处。调用点不必改。"""
    from .exit_gate import gate_text

    return gate_text(text)


def _sanitize_meta_lines_legacy(text: str) -> str:
    """旧实现（已不再被调用，留档便于对照回归）。"""
    if not text:
        return text
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S | re.I)'''

HOOK = '''

    @filter.on_llm_tool_respond()
    async def _sh_tool_gate(self, event: AstrMessageEvent, tool, tool_args, tool_result):
        """工具返回值统一出口（报告第 10 章）：进上下文前过同一道闸。"""
        try:
            from .exit_gate import gate_tool_result

            n = gate_tool_result(tool_result)
            if n:
                logger.debug("[exit-gate] 工具 %s 返回洗净 %d 段",
                             getattr(tool, "name", "?"), n)
        except Exception as exc:  # noqa: BLE001 - 闸门坏了也不能拦住回复
            logger.warning("[exit-gate] 工具返回净化失败：%s", exc)
'''


def patch(path, pairs, backup_tag):
    src = io.open(path, encoding="utf-8").read()
    for old, new in pairs:
        assert src.count(old) == 1, "命中次数异常(%d)：%s" % (src.count(old), old[:40])
        src = src.replace(old, new)
    shutil.copy2(path, "%s.bak_%s_%s" % (path[:-3], backup_tag, TS))
    io.open(path, "w", encoding="utf-8", newline="\n").write(src)
    py_compile.compile(path, doraise=True)
    print("OK %s" % path.split("\\")[-1])


patch(CORE, [(OLD_CORE, NEW_CORE)], "exitgate")

src = io.open(MAIN, encoding="utf-8").read()
anchor = "    @filter.on_llm_request()"
assert src.count(anchor) >= 1
# 挂在第一个 on_llm_request 之前（类体内，装饰器位置合法）
src = src.replace(anchor, HOOK.lstrip("\n") + "\n" + anchor, 1)
shutil.copy2(MAIN, MAIN[:-3] + ".bak_exitgate_%s" % TS)
io.open(MAIN, "w", encoding="utf-8", newline="\n").write(src)
py_compile.compile(MAIN, doraise=True)
print("OK main.py 已挂 on_llm_tool_respond")
