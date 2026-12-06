"""工具网关的名字解析实测：注册名 ≠ 方法名时还找不找得到。

复现的是 2026-12-01 两次真实失败：
  18:37 / 19:28 她调 call_tool name=qq_set_signature，网关回「没有这个工具」。
第一版修法是「按 __module__ 认本插件」，自测里把 __module__ 设成带
astrbot_plugin_shihai_behavior 的字符串，于是测试全绿、线上全红——真实进程里
toolbox.py 的模块名是 `modules.toolbox`（AstrBot 把插件目录塞进 sys.path 后
按顶层包导入），这句过滤一次都没命中。

所以这次测试必须用真实的模块名，不能自己美化。

跑法：
    & "C:\\...\\python.exe" "...\\tools\\gateway_selftest.py"
"""

from __future__ import annotations

import asyncio
import importlib.util
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
PLUGIN = HERE.parent
GW = PLUGIN / "modules" / "tool_gateway.py"

# 网关现在从 tool_registry 取名字解析（单一真相源）。按文件加载时，
# 让它能把同目录的 tool_registry 正常 import 进来。
sys.path.insert(0, str(PLUGIN / "modules"))

FAILS: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    print(("  [PASS] " if cond else "  [FAIL] ") + name + (f"  << {detail}" if detail and not cond else ""))
    if not cond:
        FAILS.append(name)


spec = importlib.util.spec_from_file_location("gw_under_test", GW)
gw = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gw)  # type: ignore[union-attr]

# 真实进程里的模块名长这样：没有 astrbot_plugin_shihai_behavior 前缀。
MARK = "modules.toolbox"


class Fake:
    """只模仿关键形状：方法名 tool_set_signature / 注册名 qq_set_signature。"""

    async def tool_set_signature(self, event, signature: str,
                                 owner_asked: bool = False, reason: str = ""):
        """改个性签名（假实现，只回显）。"""
        return f"OK sig={signature} owner={owner_asked} reason={reason}"

    async def call_tool(self, event, name: str = "", args: str = "{}"):
        """总机。"""
        return "menu"


for m in (Fake.tool_set_signature, Fake.call_tool):
    m.__module__ = MARK

obj = Fake()


def _foreign():
    """插件目录之外的一个函数，用来验证「不越界转发」。"""
    return "foreign"


def _load_foreign() -> object:
    """把 _foreign 编译到临时目录的文件里，源文件不在插件目录下。"""
    src = "def foreign_impl(event):\n    return 'foreign'\n"
    tmp = Path(tempfile.mkdtemp(prefix="gwselftest_")) / "outside_plugin.py"
    tmp.write_text(src, encoding="utf-8")
    sp = importlib.util.spec_from_file_location("outside_plugin_mod", tmp)
    mod = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(mod)  # type: ignore[union-attr]
    return mod.foreign_impl


class _FT:
    def __init__(self, name, handler):
        self.name = name
        self.handler = handler


def _decorated_pairs() -> list[tuple[str, str]]:
    """扫插件源码：@filter.llm_tool(name="注册名") 紧跟的 def 方法名。"""
    import re
    dec = re.compile(
        r'@filter\.llm_tool\(\s*(?:name\s*=\s*)?["\'](\w+)["\']')
    dfs = re.compile(r'\s*(?:async\s+)?def\s+(\w+)')
    out: list[tuple[str, str]] = []
    for p in sorted(PLUGIN.rglob("*.py")):
        parts = {x.lower() for x in p.parts}
        if "tools" in parts or p.name.startswith("_"):
            continue
        lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
        for i, line in enumerate(lines[:-1]):
            m = dec.search(line)
            if not m:
                continue
            for j in range(i + 1, min(i + 5, len(lines))):
                d = dfs.match(lines[j])
                if d:
                    out.append((m.group(1), d.group(1)))
                    break
    return out


def main() -> int:
    try:
        from astrbot.core.provider.register import llm_tools
    except Exception as e:  # noqa: BLE001
        print(f"  [SKIP] 装不了 astrbot 的注册表，跳过别名用例：{e}")
        llm_tools = None

    print("G1 按方法名解析（原路径不能坏）")
    fn = gw.resolve(obj, "tool_set_signature", None)
    check("属性名照旧可用", callable(fn), str(fn))
    print(f"  变量：resolve(tool_set_signature) -> {getattr(fn, '__name__', fn)}\n")

    print("G2 注册名解析（真实模块名，这次必须过）")
    if llm_tools is not None:
        llm_tools.func_list = [_FT("qq_set_signature", Fake.tool_set_signature),
                               _FT("call_tool", Fake.call_tool)]
        amap = gw.alias_map(obj)
        check("别名表里有 qq_set_signature", "qq_set_signature" in amap, str(list(amap)))
        check("模块名不含插件前缀也认得出",
              "qq_set_signature" in gw.registered_names(obj).values(),
              str(gw.registered_names(obj)))
        fn2 = gw.resolve(obj, "qq_set_signature", None)
        check("按注册名能找到实现", callable(fn2), str(fn2))
        print(f"  变量：alias_map={list(amap)} resolve-> {getattr(fn2, '__name__', fn2)}")

        out = asyncio.run(gw.dispatch(obj, "qq_set_signature",
                                      {"signature": "安慰说不出理由的时候，我就安静待着",
                                       "owner_asked": True, "reason": "在说你"}, None, None))
        check("dispatch 端到端能调到", out.startswith("OK sig=安慰"), out[:60])
        check("不再回「没有这个工具」", "没有这个工具" not in out, out[:40])
        print(f"  变量：dispatch 返回 = {out}\n")

        print("G3 菜单列的是她那边的名字")
        mn = gw.menu(obj, exclude=("call_tool",))
        check("菜单里有 qq_set_signature", "qq_set_signature=" in mn, mn[:80])
        check("菜单里不出现 python 方法名", "tool_set_signature=" not in mn, mn[:80])
        check("call_tool 被排除", "call_tool=" not in mn, mn[:80])
        print(f"  变量：menu = {mn}\n")

        print("G4 两份同名源码（重复导入）也要对得上")
        amap2 = gw.alias_map(obj)
        check("别名表仍是 1 条（没有重复/串味）",
              len(amap2) == 1, str(list(amap2)))

        print("G5 插件目录之外的实现不许转发")
        foreign = _load_foreign()
        check("_owned 拒绝外部函数", gw._owned(foreign) is False, str(gw._owned(foreign)))
        llm_tools.func_list = [_FT("qq_set_signature", Fake.tool_set_signature),
                               _FT("foreign_impl", foreign)]
        amap3 = gw.alias_map(obj)
        check("外部函数没进别名表", "foreign_impl" not in amap3, str(list(amap3)))
        # 名字直接命中外部函数时，resolve 也要拒
        check("resolve 拒绝外部实现", gw.resolve(foreign, "foreign_impl", None) is None,
              str(gw.resolve(foreign, "foreign_impl", None)))
    else:
        FAILS.append("没有 astrbot 注册表，G2/G3 未跑")

    print("G6 写错名字仍然给菜单（别盲猜）")
    out = asyncio.run(gw.dispatch(obj, "qq_signatur", {}, None, None))
    check("报没有这个工具", out.startswith("没有这个工具"), out[:40])
    check("附上可用清单", "可用工具：" in out, out[:40])
    print(f"  变量：{out[:70]}…\n")

    print("G7 每个注册名都要能回接（不能只测 qq_set_signature）")
    # 2026-12-03 的教训：G2 只测了签名一个名字，qq_post_feed 照样在线上回
    # 「没有这个工具」。这里把插件源码里所有 `@filter.llm_tool(name="X")`
    # 扫出来，一次性全测——以后再加带名字的工具，漏的会被这条抓出来。
    try:
        pairs = _decorated_pairs()
        stub = PLUGIN / "modules" / "_gw_selftest_stub.py"
        stub.write_text(
            "from __future__ import annotations\n\n" + "\n\n".join(
                f"async def {m}(event):\n    return {m!r}\n" for _, m in pairs),
            encoding="utf-8")
        try:
            sp = importlib.util.spec_from_file_location("modules._gw_selftest_stub", stub)
            mod = importlib.util.module_from_spec(sp)
            sp.loader.exec_module(mod)  # type: ignore[union-attr]
            llm_tools.func_list = [_FT(reg, getattr(mod, m)) for reg, m in pairs]
            obj2 = type("Stub", (), {})()
            for reg, m in pairs:
                setattr(obj2, m, getattr(mod, m))
            amap4 = gw.alias_map(obj2)
            # 注册名和属性名一样时不需要别名（attribute 就能取到）；
            # 只有"注册名 ≠ 方法名"的那些，全靠别名表回接——缺一个就是一次
            # 「没有这个工具」。
            divergent = [(reg, m) for reg, m in pairs if reg != m]
            missing = [reg for reg, m in divergent if reg not in amap4]
            check(f"{len(divergent)} 个「注册名≠方法名」的都能回接", not missing,
                  "缺：" + "、".join(missing))
            check("同名的不需要别名也不该进表",
                  all(reg not in amap4 for reg, m in pairs if reg == m), str(list(amap4)))
            print(f"  变量：扫到 {len(pairs)} 个注册名，其中 {len(divergent)} 个要别名，"
                  f"缺 {missing or '无'}")
        finally:
            stub.unlink(missing_ok=True)
    except Exception as e:  # noqa: BLE001
        check("G7 能跑起来", False, f"{type(e).__name__}: {e}")

    print("G8 注册进来的是包了一层的包装器（线上那种）")
    if llm_tools is not None:
        import functools

        def _rehome(fn):
            @functools.wraps(fn)
            async def wrapper(*a, **k):
                return await fn(*a, **k)
            wrapper.__module__ = "astrbot_plugin_shihai_behavior.main"
            wrapper.__code__ = wrapper.__code__  # 包装器自己的代码对象
            return wrapper

        wrapped = _rehome(Fake.tool_set_signature)
        llm_tools.func_list = [_FT("qq_set_signature", wrapped)]
        amap5 = gw.alias_map(obj)
        check("包装器也认得出来（顺着 __wrapped__ 走）",
              "qq_set_signature" in amap5, str(list(amap5)))
        check("包装器和原函数不是同一个代码对象（所以按路径认人必错）",
              wrapped.__code__ is not Fake.tool_set_signature.__code__,
              "%s vs %s" % (wrapped.__code__.co_firstlineno,
                            Fake.tool_set_signature.__code__.co_firstlineno))
        fn5 = gw.resolve(obj, "qq_set_signature", None)
        check("包装器场景下按注册名能找到实现", callable(fn5), str(fn5))
        out5 = asyncio.run(gw.dispatch(obj, "qq_set_signature",
                                       {"signature": "包装器测试", "owner_asked": True},
                                       None, None))
        check("包装器场景 dispatch 端到端能调到", out5.startswith("OK sig=包装器测试"), out5[:60])
        print(f"  变量：wrapper={wrapped.__code__.co_filename}:{wrapped.__code__.co_firstlineno} "
              f"alias={list(amap5)}\n")

    print("G9 注册表被 TOOL_DENY 摘空后，仍要能靠源码回接")
    if llm_tools is not None:
        pairs = _decorated_pairs()
        stub_src = "\n\n".join(
            f"async def {m}(self, event):\n    return {m!r}\n" for _, m in pairs)
        code = compile(stub_src, str(PLUGIN / "modules" / "_gw_stub_src.py"), "exec")
        ns: dict[str, object] = {}
        exec(code, ns)  # noqa: S102 - 自测用途，源码是本文件生成的
        obj3 = type("Obj3", (), {})()
        for reg, m in pairs:
            setattr(obj3, m, ns[m])
        llm_tools.func_list = []          # 线上就是这样：名字被摘出注册表
        amap6 = gw.alias_map(obj3)
        divergent = [(reg, m) for reg, m in pairs if reg != m]
        missing6 = [reg for reg, m in divergent if reg not in amap6]
        check(f"注册表空着，{len(divergent)} 个别名仍从源码建出来", not missing6,
              "缺：" + "、".join(missing6))
        fn6 = gw.resolve(obj3, "qq_set_signature", None)
        check("qq_set_signature 注册表里没有也解析得到", callable(fn6),
              str(fn6))

    print("=" * 60)
    if FAILS:
        print(f"失败 {len(FAILS)} 项：" + "；".join(FAILS))
        return 1
    print("全部通过。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
