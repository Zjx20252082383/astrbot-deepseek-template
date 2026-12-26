# -*- coding: utf-8 -*-
"""验证 draw.py 里「profile 撞车」的人话映射与报错清洗（不依赖 AstrBot 运行时）。
"""
import ast
import pathlib

DRAW = pathlib.Path(__file__).resolve().parents[2] / "data" / "plugins" / "astrbot_plugin_shihai_behavior" / "draw.py"

src = DRAW.read_text(encoding="utf-8")
tree = ast.parse(src)

ns = {}
target_methods = {"_browse_stderr_tail", "_browse_busy_text"}
for node in ast.walk(tree):
    if isinstance(node, ast.ClassDef):
        for item in node.body:
            if isinstance(item, ast.FunctionDef) and item.name in target_methods:
                mod = ast.Module(body=[item], type_ignores=[])
                code = compile(ast.fix_missing_locations(mod), str(DRAW), "exec")
                exec(code, ns)

# _STDERR_NOISE 是类属性，直接取它的源码值
noise = []
for node in ast.walk(tree):
    if isinstance(node, ast.Assign) and any(
            getattr(t, "id", "") == "_STDERR_NOISE" for t in node.targets):
        noise = ast.literal_eval(node.value)
ns["_STDERR_NOISE"] = tuple(noise)
ns.setdefault("re", __import__("re"))


class Fake:
    _STDERR_NOISE = tuple(noise)

    def _browse_stderr_tail(self, err, limit=200):
        return ns["_browse_stderr_tail"](self, err, limit)

    def _browse_busy_text(self, out, err):
        return ns["_browse_busy_text"](self, out, err)


f = Fake()
ok = True


def check(name, cond, extra=""):
    global ok
    if cond:
        print("PASS", name)
    else:
        ok = False
        print("FAIL", name, extra)


# 1. 真被占用 → 人话
busy = f._browse_busy_text("", "PROFILE_BUSY: 另一个进程正在用这个抖音登录 profile")
check("PROFILE_BUSY在stderr也认", "被占着" in busy, busy)
check("PROFILE_BUSY在stdout也认", "被占着" in f._browse_busy_text(
    "PROFILE_BUSY: x", ""))
check("正常输出不误报", f._browse_busy_text("SEARCH_JSON:[]", "") == "")

# 2. Playwright 那坨垃圾要被洗掉
real_err = """playwright._impl._errors.TargetClosedError: BrowserType.launch_persistent_context: Target page, context or browser has been closed
Browser logs:

<launching> C:\\chrome.exe --disable-field-trial-config --user-data-dir=E:\\x --remote-debugging-pipe about:blank
<launched> pid=23840
[pid=23840][out] ????
Call log:
  - <launching> C:\\chrome.exe --user-data-dir=E:\\x
  - [pid=23840] starting temporary directories cleanup
  - [pid=23840] finished temporary directories cleanup
  - [pid=23840] <gracefully close end>
"""
tail = f._browse_stderr_tail(real_err)
check("命令行长串被滤掉", "--user-data-dir" not in tail, tail)
check("清理目录噪音被滤掉", "temporary directories" not in tail, tail)
check("保留真实原因", "TargetClosedError" in tail or "browser has been closed" in tail, tail)
check("尾巴长度受控", len(tail) <= 200, len(tail))

# 3. 空 err 走兜底
check("空err不炸", f._browse_stderr_tail("") == "")

print("ALL_PASS" if ok else "FAILED")
raise SystemExit(0 if ok else 1)
