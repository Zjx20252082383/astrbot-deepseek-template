# -*- coding: utf-8 -*-
"""直接读值的单元测试：不重启、不看现象，只断言函数返回值。

覆盖本轮两个「改在状态管理核心路径」的点：
    1) modules.memory._mem_rel_time —— 必须**天级分桶**（同一天内一字不变）
    2) modules.tool_retriever.ToolRetriever._sticky_merge —— 会话粘滞的复用/切换判定

为什么要绕开运行时验证：这两处错了不会报错，只会让记忆时间标注失真、
缓存分层错配，日志里看不出来。只有直接断言返回值才抓得住。

关于加载方式：
    · memory.py 牵连 base/commitments/memory_v2 等一堆模块，为了**不把测试
    绑在它们身上**，这里用 AST 从**真实源码文件**里抽出 _mem_rel_time 这一个
    函数节点来编译执行——测的是线上那份代码，不是另抄一份副本。
    · tool_retriever.py 依赖少，用一个合成包把它和 tool_families 装进去。

跑法：python -m unittest discover -s scripts/token_budget/tests -v
"""
import ast
import importlib.util
import sys
import time
import types
import unittest
from pathlib import Path

PLUGIN_DIR = Path(__file__).resolve().parents[3] / "data" / "plugins" / "astrbot_plugin_shihai_behavior"
MOD_DIR = PLUGIN_DIR / "modules"


def _install_astrbot_stubs():
    class _Logger:
        def info(self, *a, **k):
            pass

        warning = error = debug = exception = info

    astrbot = types.ModuleType("astrbot")
    astrbot.logger = _Logger()

    api = types.ModuleType("astrbot.api")
    api.__path__ = []

    event = types.ModuleType("astrbot.api.event")

    class AstrMessageEvent:
        pass

    class _Filter:
        def __getattr__(self, _name):
            def _deco(*_a, **_k):
                def _wrap(fn):
                    return fn
                return _wrap
            return _deco

    event.AstrMessageEvent = AstrMessageEvent
    event.MessageChain = object
    event.filter = _Filter()

    comps = types.ModuleType("astrbot.api.message_components")

    class Plain:
        pass

    comps.Plain = Plain

    sys.modules["astrbot"] = astrbot
    sys.modules["astrbot.api"] = api
    sys.modules["astrbot.api.event"] = event
    sys.modules["astrbot.api.message_components"] = comps


_install_astrbot_stubs()


def _load_from_source(filename, func_name):
    """从模块源码里抽出某个函数节点并编译执行（测的就是线上那份源码）。
"""
    src = (MOD_DIR / filename).read_text(encoding="utf-8")
    tree = ast.parse(src)
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == func_name:
            node.decorator_list = []          # 去掉 @staticmethod：编译成普通函数
            mod = ast.Module(body=[node], type_ignores=[])
            ast.fix_missing_locations(mod)
            ns = {"time": time}
            exec(compile(mod, str(MOD_DIR / filename), "exec"), ns)  # noqa: S102
            return ns[func_name]
    raise RuntimeError(f"{filename} 里找不到 {func_name}（是不是被改名了？）")


class TestMemRelTime(unittest.TestCase):
    """相对时间必须按天分桶——按分钟/小时会让记忆块每分钟产出新文本，打碎前缀缓存。
"""

    @classmethod
    def setUpClass(cls):
        # 存成 staticmethod，避免被 unittest 当成实例方法绑上 self
        cls.fn = staticmethod(_load_from_source("memory.py", "_mem_rel_time"))

    def test_today(self):
        now = int(time.time())
        self.assertEqual(self.fn(now - 600), "今天")
        self.assertEqual(self.fn(now - 86390), "今天")

    def test_yesterday(self):
        now = int(time.time())
        self.assertEqual(self.fn(now - 90000), "昨天")

    def test_days(self):
        now = int(time.time())
        self.assertEqual(self.fn(now - 3 * 86400), "3天前")
        self.assertEqual(self.fn(now - 10 * 86400), "10天前")

    def test_stable_within_minute(self):
        """核心断言：跨分钟调用，同一 ts 的输出必须完全相同。
"""
        ts = int(time.time()) - 3600
        a = self.fn(ts)
        time.sleep(0.2)
        b = self.fn(ts)
        self.assertEqual(a, b)

    def test_no_fine_granularity(self):
        ts = int(time.time()) - 125
        out = self.fn(ts)
        for bad in ("分钟", "小时", "刚刚"):
            self.assertNotIn(bad, out, f"相对时间又变回细粒度：{out}")


class TestStickyMerge(unittest.TestCase):
    """会话粘滞：top-1 命中在前一轮集合内就原样复用，否则整体切换。
"""

    @classmethod
    def setUpClass(cls):
        pkg = types.ModuleType("shihai_test_pkg")
        pkg.__path__ = [str(MOD_DIR)]
        sys.modules["shihai_test_pkg"] = pkg

        def load(name):
            spec = importlib.util.spec_from_file_location(
                f"shihai_test_pkg.{name}", MOD_DIR / f"{name}.py")
            mod = importlib.util.module_from_spec(spec)
            sys.modules[f"shihai_test_pkg.{name}"] = mod
            spec.loader.exec_module(mod)
            return mod

        load("tool_families")
        cls.tr = load("tool_retriever")

    def _retriever(self):
        r = self.tr.ToolRetriever.__new__(self.tr.ToolRetriever)
        r._sticky = {}
        r.top_k = 10
        r._index = {}
        return r

    def test_first_call_pins(self):
        r = self._retriever()
        keep = ["a", "b", "c"]
        self.assertEqual(r._sticky_merge("s1", keep, ["a"]), keep)
        self.assertEqual(r._sticky["s1"], keep)

    def test_reuse_when_top1_covered(self):
        r = self._retriever()
        r._sticky_merge("s1", ["a", "b", "c"], ["a"])
        out = r._sticky_merge("s1", ["x", "y"], ["a"])
        self.assertEqual(out, ["a", "b", "c"])
        self.assertEqual(r._sticky["s1"], ["a", "b", "c"])

    def test_switch_when_top1_not_covered(self):
        r = self._retriever()
        r._sticky_merge("s1", ["a", "b"], ["a"])
        out = r._sticky_merge("s1", ["x", "y"], ["x"])
        self.assertEqual(out, ["x", "y"])

    def test_sessions_isolated(self):
        r = self._retriever()
        r._sticky_merge("s1", ["a"], ["a"])
        self.assertEqual(r._sticky_merge("s2", ["x"], ["x"]), ["x"])

    def test_oversize_forces_switch(self):
        r = self._retriever()
        big = [f"t{i}" for i in range(self.tr.STICKY_MAX + 2)]
        r._sticky_merge("s1", big, [big[0]])
        self.assertEqual(r._sticky_merge("s1", ["z"], [big[0]]), ["z"])

    def test_high_risk_never_dropped(self):
        """红线：高危工具必须常驻，粘滞不能把它换掉。
"""
        r = self._retriever()
        r._index = {"shell_run": {"text": "shell", "vec": [1.0]},
                    "read_file": {"text": "read", "vec": [1.0]}}
        keep = r._with_high_risk(["a"])
        self.assertIn("shell_run", keep)
        self.assertIn("read_file", keep)


if __name__ == "__main__":
    unittest.main(verbosity=2)
