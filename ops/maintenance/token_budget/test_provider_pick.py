# -*- coding: utf-8 -*-
"""provider_pick 的单测（2026-11-20）。

覆盖四个场景：
    1. id 已注册 → 取到指定副本（不思考的 provider）
    2. id 为空 → 走会话模型（旧行为）
    3. id 拼错（inst_map 里没有）→ 回落会话模型，不抛异常
    4. get_provider_by_id 自己抛异常 → 仍然回落，不把后台循环打死
"""
import sys
from pathlib import Path

MODULES = Path(__file__).resolve().parents[2] / "plugins" / "astrbot_plugin_shihai_behavior" / "modules"
sys.path.insert(0, str(MODULES))

from provider_pick import pick_provider  # noqa: E402


class FakeProvider:
    def __init__(self, pid):
        self.provider_config = {"id": pid}


class FakePM:
    def __init__(self, mapping):
        self.inst_map = mapping


class FakeContext:
    def __init__(self, mapping, using="main", raiser=False):
        self._m = mapping
        self._using = FakeProvider(using)
        self.provider_manager = FakePM(mapping)
        self._raiser = raiser

    def get_provider_by_id(self, pid):
        if self._raiser:
            raise ValueError(f"提供商 {pid} 不存在")
        return self._m[pid]

    def get_using_provider(self):
        return self._using


CASES = []


def case(name):
    def deco(fn):
        CASES.append((name, fn))
        return fn
    return deco


@case("已注册的 id 取到对应副本")
def _():
    inst = FakeProvider("nothink")
    ctx = FakeContext({"nothink": inst})
    got = pick_provider(ctx, "nothink", "t1")
    assert got is inst, got


@case("id 为空走会话模型")
def _():
    ctx = FakeContext({"nothink": FakeProvider("nothink")})
    got = pick_provider(ctx, "", "t2")
    assert got.provider_config["id"] == "main"


@case("id 拼错时回落会话模型且不抛")
def _():
    ctx = FakeContext({"nothink": FakeProvider("nothink")})
    got = pick_provider(ctx, "typo_id", "t3")
    assert got.provider_config["id"] == "main"


@case("getter 抛异常也不崩")
def _():
    ctx = FakeContext({"nothink": FakeProvider("nothink")}, raiser=True)
    got = pick_provider(ctx, "nothink", "t4")
    assert got is not None and got.provider_config["id"] == "main"


@case("context 完全没有 provider_manager 也不崩")
def _():
    class Bare:
        def get_using_provider(self):
            return FakeProvider("main")
    got = pick_provider(Bare(), "nothink", "t5")
    assert got.provider_config["id"] == "main"


def main():
    ok = 0
    for name, fn in CASES:
        try:
            fn()
            print(f"  PASS {name}")
            ok += 1
        except Exception as exc:  # noqa: BLE001
            print(f"  FAIL {name}: {type(exc).__name__} {exc}")
    print(f"\n结果：{ok} 通过 / {len(CASES) - ok} 失败")
    return 0 if ok == len(CASES) else 1


if __name__ == "__main__":
    sys.exit(main())
