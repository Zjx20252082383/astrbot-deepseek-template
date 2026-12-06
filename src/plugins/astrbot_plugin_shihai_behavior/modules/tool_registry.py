"""工具名的唯一真相源。

为什么单独一层（2026-12-01，第二次栽在改签名上之后）：
工具名字在这套代码里被四个地方各记一份——固定集 PINNED_TOOLS、核心集 CORE_TOOLS、
禁用集 TOOL_DENY、总机 call_tool 的说明文字——再加上 AstrBot 自己的注册表。
四份手写名单 + 一份运行期注册表，谁改了工具名都可能有一份没跟上，于是出现
"名字还在名单里、实现早就没了"的死条目，或者反过来。
这个模块只干一件事：从运行期注册表出发，回答「这个工具是谁、本插件能不能调、
名单里哪些名字已经不存在」。上层（网关、启动自检、审计脚本）都从这里取答案，
不再各写一套辨认逻辑。

身份键用「源文件绝对路径 + 函数定义首行行号」，不看 __module__：
toolbox.py 在运行时的模块名是 `modules.toolbox`（插件目录进了 sys.path 后按顶层
包导入），而 main.py 是 `astrbot_plugin_shihai_behavior.main`。按模块名过滤必错。
"""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable, Iterable

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
PLUGIN_MARK = PLUGIN_ROOT.name

_DEC = re.compile(r'@filter\.llm_tool\(\s*(?:name\s*=\s*)?["\'](\w+)["\']')
_DEF = re.compile(r'\s*(?:async\s+)?def\s+(\w+)')


@lru_cache(maxsize=1)
def source_pairs() -> tuple[tuple[str, str], ...]:
    """静态扫源码：注册名 → python 方法名。

    为什么不能只靠运行期注册表（2026-12-03 线上取证）：
    `getattr(plugin, "qq_set_signature")` 是 None，`llm_tools.func_list` 里也
    根本没有这个名字——被 TOOL_DENY 摘掉的工具在注册表里已经不存在了，
    所以「按注册表建别名表」永远是 0 条。名字的对应关系只存在于源码里：
    `@filter.llm_tool(name="qq_set_signature")` 下面那个 `def tool_set_signature`。
    """
    out: list[tuple[str, str]] = []
    for p in sorted(PLUGIN_ROOT.rglob("*.py")):
        parts = {x.lower() for x in p.parts}
        if "tools" in parts or p.name.startswith("_"):
            continue
        try:
            lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
        except Exception:  # noqa: BLE001
            continue
        for i, line in enumerate(lines[:-1]):
            m = _DEC.search(line)
            if not m:
                continue
            for j in range(i + 1, min(i + 5, len(lines))):
                d = _DEF.match(lines[j])
                if d:
                    out.append((m.group(1), d.group(1)))
                    break
    return tuple(out)


def code_of(fn: Callable):
    """拿到函数真正的代码对象；遇到包装器顺着 __wrapped__ 往里走。

    2026-12-03 线上实测：AstrBot 注册进 llm_tools 的 handler 有时是套了一层的
    包装器（`_rehome_handlers` 那类改写），它的 co_filename 指向包装器所在的
    文件，按路径+行号认身份就全配对不上——于是别名表整张空（日志「别名 0 个」），
    四个被摘出清单的名字照样回「没有这个工具」。改用代码对象本身作身份键：
    同一个函数（含绑定方法）的 __code__ 是同一个对象，跟路径怎么写无关。
    """
    fn = getattr(fn, "__func__", fn)
    # 先往包装器里面剥，再取代码对象：注册进 llm_tools 的 handler 可能是
    # functools.wraps 包了一层的，包装器自己的 __code__ 指向包装文件。
    for _ in range(4):
        inner = getattr(fn, "__wrapped__", None)
        if inner is None:
            break
        fn = getattr(inner, "__func__", inner)
    return getattr(fn, "__code__", None)


def src_key(fn: Callable):
    """身份键 = 代码对象。字典键要可哈希，代码对象正好是。"""
    return code_of(fn)


def src_label(fn: Callable) -> str:
    """只用于日志：`文件名:首行`，方便人看一眼就知道是谁。"""
    code = code_of(fn)
    if code is None:
        return ""
    try:
        return "%s:%d" % (Path(str(code.co_filename)).name, int(code.co_firstlineno))
    except Exception:  # noqa: BLE001
        return ""


def owned(fn: Callable) -> bool:
    """是不是本插件目录里的实现（按源文件判定，不看模块名）。"""
    code = code_of(fn)
    if code is not None:
        raw = str(code.co_filename)
        if PLUGIN_MARK in raw:          # 绝对路径或相对路径里带插件目录名，都算
            return True
        try:
            Path(raw).resolve().relative_to(PLUGIN_ROOT)
            return True
        except Exception:  # noqa: BLE001
            pass
    mod = getattr(getattr(fn, "__func__", fn), "__module__", "") or ""
    return PLUGIN_MARK in mod


def live_tools() -> list[Any]:
    """当前进程里注册过的全部工具（含别的插件与框架内建的）。"""
    try:
        from astrbot.core.provider.register import llm_tools
    except Exception:  # noqa: BLE001
        return []
    return list(getattr(llm_tools, "func_list", []) or [])


def live_names() -> set[str]:
    return {str(getattr(t, "name", "") or "") for t in live_tools()} - {""}


def method_index(obj: Any) -> dict[Any, str]:
    """obj 自己的方法建表：身份键（代码对象）→ python 方法名。"""
    out: dict[tuple[str, int], str] = {}
    for name in dir(obj):
        if name.startswith("__"):
            continue
        try:
            attr = getattr(obj, name)
        except Exception:  # noqa: BLE001
            continue
        if not callable(attr):
            continue
        k = src_key(attr)
        if k is not None and k not in out:
            out[k] = name
    return out


def registered_names(obj: Any) -> dict[str, str]:
    """python 方法名 → LLM 工具注册名（只收本插件能调到的）。"""
    out: dict[str, str] = {}
    local = method_index(obj)
    for ft in live_tools():
        reg = str(getattr(ft, "name", "") or "")
        handler = getattr(ft, "handler", None)
        k = src_key(handler)
        if not reg:
            continue
        py = local.get(k) if k is not None else None
        if not py:
            # 兜底：有的包装器既改代码对象又不挂 __wrapped__，但 __name__ 还留着。
            nm = str(getattr(getattr(handler, "__func__", handler), "__name__", "") or "")
            if nm and callable(getattr(obj, nm, None)):
                py = nm
        if py and reg != py:
            out[py] = reg
    return out


def alias_map(obj: Any) -> dict[str, Callable]:
    """注册名 → 绑定的实现（只收本插件自己的）。

    两个来源合并：
    1) 运行期注册表还挂着的（没被摘掉的工具）；
    2) 源码里写着的 `@llm_tool(name=…)`——**被 TOOL_DENY 摘掉的工具只剩这条**，
       线上报「没有这个工具」的四个名字全靠它回接。
    """
    out: dict[str, Callable] = {}
    for py, reg in registered_names(obj).items():
        fn = getattr(obj, py, None)
        if callable(fn) and (owned(fn) or py in method_index(obj).values()):
            out[reg] = fn
    for reg, py in source_pairs():
        if reg == py or reg in out:
            continue
        fn = getattr(obj, py, None)
        if callable(fn) and owned(fn):
            out[reg] = fn
    return out


def unknown_names(names: Iterable[str]) -> list[str]:
    """名单里哪些名字在运行期注册表里根本不存在（死条目/拼错的）。"""
    live = live_names()
    return sorted(n for n in set(names) if n and n not in live)
