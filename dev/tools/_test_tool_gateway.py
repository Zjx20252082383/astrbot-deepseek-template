"""网关自测：白名单、参数过滤、错误不外抛、同步/异步/生成器三种返回。"""

import asyncio
import sys

sys.path.insert(0, r"E:\Users\zjx\Desktop\deepseek接QQ小号\data\plugins\astrbot_plugin_shihai_behavior")

from modules.tool_gateway import dispatch, parse_args  # noqa: E402

ALLOW = frozenset(("echo_tool", "gen_tool", "boom_tool"))


class Fake:
    async def echo_tool(self, event, text: str = "", times: int = 1):
        return "echo:%s×%d" % (text, times)

    async def gen_tool(self, event, text: str = ""):
        yield "a"
        yield None
        yield "b"

    async def boom_tool(self, event):
        raise RuntimeError("炸了")

    def not_allowed(self, event):
        return "不该被调到"


async def main():
    ev = object()
    ok = 0
    checks = []

    out = await dispatch(Fake(), "echo_tool", {"text": "晚安"}, ALLOW, ev)
    checks.append((out == "echo:晚安×1", "普通异步", out))
    out = await dispatch(Fake(), "echo_tool", {"text": "晚安", "times": 2}, ALLOW, ev)
    checks.append((out == "echo:晚安×2", "显式参数", out))
    out = await dispatch(Fake(), "gen_tool", {"text": "x"}, ALLOW, ev)
    checks.append((out == "ab", "异步生成器拼接收", out))
    out = await dispatch(Fake(), "boom_tool", {}, ALLOW, ev)
    checks.append((out.startswith("调用失败：RuntimeError"), "异常不外抛", out))
    out = await dispatch(Fake(), "not_allowed", {}, ALLOW, ev)
    checks.append((out.startswith("没有这个工具"), "白名单外拒绝", out))
    out = await dispatch(Fake(), "echo_tool", {"nope": 1}, ALLOW, ev)
    checks.append((out.startswith("参数名不认识"), "未知参数拒绝", out))
    out = await dispatch(Fake(), "", {}, ALLOW, ev)
    checks.append((out.startswith("可用工具"), "空名回菜单", out))

    checks.append((parse_args('{"text":"嗨"}') == {"text": "嗨"}, "JSON 解析", ""))
    checks.append((parse_args("乱写") == {}, "非法 JSON 当空", ""))
    checks.append((parse_args("") == {}, "空串当空", ""))

    for good, label, got in checks:
        print(("OK   " if good else "FAIL ") + label + ("" if good else " → %r" % (got,)))
        ok += bool(good)
    print("\n%d/%d 通过" % (ok, len(checks)))
    if ok != len(checks):
        raise SystemExit(1)


asyncio.run(main())
