"""在不启动 AstrBot 的情况下验证插件参数解析（给 astrbot 造一个假壳）。
"""

import logging
import sys
import types

for name in ["astrbot", "astrbot.api", "astrbot.api.event", "astrbot.api.star"]:
    sys.modules[name] = types.ModuleType(name)

sys.modules["astrbot.api"].AstrBotConfig = dict
sys.modules["astrbot.api"].logger = logging.getLogger("t")

ev = types.ModuleType("astrbot.api.event")
ev.AstrMessageEvent = object


class _Filter:
    @staticmethod
    def llm_tool(name):
        return lambda fn: fn

    @staticmethod
    def command(name):
        return lambda fn: fn


ev.filter = _Filter
sys.modules["astrbot.api.event"] = ev

st = types.ModuleType("astrbot.api.star")
st.Context = object


class Star:
    def __init__(self, context=None):
        pass


st.Star = Star
st.register = lambda *a, **k: (lambda c: c)
sys.modules["astrbot.api.star"] = st

sys.path.insert(0, r"E:\Users\zjx\Desktop\deepseek接QQ小号\data\plugins\astrbot_plugin_shihai_phone")
import main as P  # noqa: E402

cases = [
    ("tap 正常", "tap", "0.5,0.8"),
    ("tap 全角逗号", "tap", "0.5，0.8"),
    ("tap 越界", "tap", "-3,9"),
    ("tap 非数字", "tap", "abc,0.5"),
    ("tap 只给一个数", "tap", "0.5"),
    ("long_press", "long_press", "0.3,0.7,900"),
    ("swipe", "swipe", "0.5,0.8,0.5,0.3,300"),
    ("open", "open", "抖音"),
    ("open 空", "open", ""),
    ("open_url", "open_url", "douyin://home"),
    ("open_url 带引号", "open_url", "「https://www.bilibili.com」"),
    ("set_alarm 全串", "set_alarm", "7,30,起床"),
    ("set_alarm 冒号", "set_alarm", "7:30,吃药"),
    ("set_alarm 只有时分", "set_alarm", "7,30"),
    ("set_alarm 只有小时", "set_alarm", "7"),
    ("set_alarm 小时非数字", "set_alarm", "七,30"),
    ("set_alarm 分钟非数字", "set_alarm", "7,abc"),
    ("key", "key", "recents"),
    ("back", "back", ""),
    ("怪异动作", "touch", "1,1"),
]
for label, act, args in cases:
    print(f"{label:14s} -> {P._parse_action(act, args)}")
