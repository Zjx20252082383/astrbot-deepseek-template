# -*- coding: utf-8 -*-
"""HUMANAS_TOOLS 真跑测试：remember_person / send_group_msg 真调函数体。

只把 __file__ 指向临时目录（避免写真实学习层），其余全真跑。
"""
import asyncio
import json
import sys
import tempfile
from pathlib import Path

PLUGPARENT = Path(r"E:\Users\zjx\Desktop\deepseek接QQ小号\data\plugins")
sys.path.insert(0, str(PLUGPARENT))
import astrbot_plugin_shihai_behavior.main as M  # noqa: E402

CASES = []


def case(fn):
    CASES.append(fn)
    return fn


class FakeEvent:
    def __init__(self, sender, origin, bot=None):
        self._sender = sender
        self.unified_msg_origin = origin
        self.bot = bot

    def get_sender_id(self):
        return self._sender


class FakeBot:
    def __init__(self):
        self.calls = []

    async def call_action(self, action, **kw):
        self.calls.append((action, kw))
        return {"status": "ok"}


class FakeSelf(M.ShihaiBehaviorPlugin):
    def __init__(self, tmp):
        self.tmp = tmp
        self.owner_qid = "10000001"
        self.config = {
            "owner_qid": "10000001",
            "bot_qid": "10000002",
            "known_people": {"3165651266": ["燏", "鑫鑫的姐姐"]},
        }


OWNER = "10000001"
PRIV = "qq:FriendMessage:10000001"
GROUP = "qq:GroupMessage:10000001_900000001"


def _sandbox():
    """把模块的 __file__ 指到临时工程，函数里的 parents[3] 就落到 tmp。"""
    tmp = Path(tempfile.mkdtemp())
    plug = tmp / "data" / "plugins" / "astrbot_plugin_shihai_behavior"
    plug.mkdir(parents=True)
    (tmp / "data" / "plugin_data" / "shihai").mkdir(parents=True)
    return tmp, plug


def run(fn):
    tmp, plug = _sandbox()
    from astrbot_plugin_shihai_behavior import dafeiyu_core as dc
    old, old_dc = M.__file__, dc.__file__
    M.__file__ = str(plug / "main.py")
    dc.__file__ = str(plug / "dafeiyu_core.py")
    try:
        return fn(tmp, FakeSelf(tmp))
    finally:
        M.__file__, dc.__file__ = old, old_dc


@case
def t1_私聊介绍就记住():
    def body(tmp, me):
        ev = FakeEvent(OWNER, PRIV)
        out = asyncio.run(M.ShihaiBehaviorPlugin.remember_person(
            me, ev, name="Echo", relation="双胞胎弟弟"))
        assert out.startswith("记住了"), out
        learned = json.loads((tmp / "data" / "plugin_data" / "shihai"
                              / "known_people_learned.json").read_text(encoding="utf-8"))
        assert learned.get(OWNER) == ["Echo", "双胞胎弟弟"], learned
        return out
    return run(body)


@case
def t2_群里不记():
    def body(tmp, me):
        out = asyncio.run(M.ShihaiBehaviorPlugin.remember_person(
            me, FakeEvent(OWNER, GROUP), name="小明", relation="同事"))
        assert "群里不记人" in out, out
        assert not (tmp / "data" / "plugin_data" / "shihai" / "known_people_learned.json").exists()
        return out
    return run(body)


@case
def t3_别人私聊不记():
    def body(tmp, me):
        out = asyncio.run(M.ShihaiBehaviorPlugin.remember_person(
            me, FakeEvent("999999", "qq:FriendMessage:999999"), name="坏人", relation="表哥"))
        assert "只有鑫鑫本人" in out, out
        return out
    return run(body)


@case
def t4_缺关系会反问():
    def body(tmp, me):
        out = asyncio.run(M.ShihaiBehaviorPlugin.remember_person(
            me, FakeEvent(OWNER, PRIV), name="Echo"))
        assert "是你的谁" in out, out
        return out
    return run(body)


@case
def t5_写后人设表真的更新():
    def body(tmp, me):
        asyncio.run(M.ShihaiBehaviorPlugin.remember_person(
            me, FakeEvent(OWNER, PRIV), name="Echo", relation="双胞胎弟弟"))
        from astrbot_plugin_shihai_behavior import dafeiyu_core as dc
        assert OWNER in dc.KNOWN_PEOPLE, dc.KNOWN_PEOPLE
        assert dc.KNOWN_PEOPLE[OWNER] == ("Echo", "双胞胎弟弟"), dc.KNOWN_PEOPLE
        assert "3165651266" in dc.KNOWN_PEOPLE, "基线被冲掉了"
        return "内存表已热更新"
    return run(body)


@case
def t6_发到场景2():
    def body(tmp, me):
        bot = FakeBot()
        out = asyncio.run(M.ShihaiBehaviorPlugin.send_group_msg(
            me, FakeEvent(OWNER, PRIV, bot), group="场景2", text="我来冒个泡"))
        assert "软创赛实验场景2" in out, out
        assert bot.calls and bot.calls[0][0] == "send_group_msg"
        assert bot.calls[0][1]["group_id"] == "900000001", bot.calls
        assert bot.calls[0][1]["message"] == "我来冒个泡"
        return out
    return run(body)


@case
def t7_名单外不发():
    def body(tmp, me):
        bot = FakeBot()
        out = asyncio.run(M.ShihaiBehaviorPlugin.send_group_msg(
            me, FakeEvent(OWNER, PRIV, bot), group="随便一个群", text="hi"))
        assert "不在名单里" in out, out
        assert not bot.calls
        return out
    return run(body)


@case
def t8_冷却挡住连刷():
    def body(tmp, me):
        bot1, bot2 = FakeBot(), FakeBot()
        asyncio.run(M.ShihaiBehaviorPlugin.send_group_msg(
            me, FakeEvent(OWNER, PRIV, bot1), group="场景1", text="第一句"))
        out = asyncio.run(M.ShihaiBehaviorPlugin.send_group_msg(
            me, FakeEvent(OWNER, PRIV, bot2), group="场景1", text="第二句"))
        assert "秒后再说" in out, out
        assert not bot2.calls
        return out
    return run(body)


@case
def t9_空话不发():
    def body(tmp, me):
        bot = FakeBot()
        out = asyncio.run(M.ShihaiBehaviorPlugin.send_group_msg(
            me, FakeEvent(OWNER, PRIV, bot), group="场景3", text="  "))
        assert "要说什么" in out, out
        assert not bot.calls
        return out
    return run(body)


def main():
    ok, bad = 0, []
    for fn in CASES:
        try:
            out = fn()
            ok += 1
            print(f"[PASS] {fn.__name__} -> {out}")
        except AssertionError as e:
            bad.append(fn.__name__)
            print(f"[FAIL] {fn.__name__}: {e}")
        except Exception as e:  # noqa: BLE001
            bad.append(fn.__name__)
            print(f"[ERROR] {fn.__name__}: {type(e).__name__}: {e}")
    print(f"\n{ok}/{len(CASES)} 通过")
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())
