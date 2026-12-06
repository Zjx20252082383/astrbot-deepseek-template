"""call_tool 加「名字→一句话」清单，并改成按模块自动认工具（不再手写白名单）。"""

import io
import py_compile
import re
import shutil
import time

MAIN = (r"E:\Users\zjx\Desktop\deepseek接QQ小号\data\plugins"
        r"\astrbot_plugin_shihai_behavior\main.py")
TS = time.strftime("%Y%m%d_%H%M")

OLD_DOC = '''        """调一个这轮没直接给你的工具。

        只在「需要的能力不在手边」时用；参数写成一个 JSON 对象。
        工具名写错会回一句没有这个工具，别改名硬试。

        Args:
            name(string): 工具名，例如 send_voice、cover_song_by_name、poke
            args(string): JSON 参数对象，例如 {"text": "晚安"}；没参数就写 {}
        """'''

NEW_DOC = '''        """调一个这轮没直接给你的低频工具（名字 → 功能）。

        poke=戳一戳；add_sticker=存表情；check_likes=看抖音赞；
        submit_douyin_code=填抖音验证码；cover_audio=发翻唱音频；
        dafeiyu_sing=唱歌；dafeiyu_draw=画图；clone_tts=克隆音色；
        tune_cover_params=调翻唱参数；share_webpage_snapshot=网页截图分享；
        get_hot_list=热榜；qq_set_signature=改签名；get_weather_meme=天气梗图；
        behavior_list/behavior_tune=看/调行为；query_schedule=查课表作息；
        revise_course=改课表；travel_plan=出行方案；task_ignore=忽略任务；
        commitment_list/commitment_update/commitment_delete=承诺账本；
        shihai_get_state/shihai_inject_emotion=心境；shihai_tune=调参。
        名字留空会回一份完整清单（含一句话），只查清单就留空。

        Args:
            name(string): 工具名，照上面清单原样写
            args(string): JSON 参数对象，例如 {"text": "晚安"}；没参数写 {}
        """'''

OLD_CALL = '''        return await dispatch(self, (name or "").strip(), parse_args(args),
                             self.GATEWAY_NAMES, event)'''
NEW_CALL = '''        return await dispatch(self, (name or "").strip(), parse_args(args),
                             None, event)'''

src = io.open(MAIN, encoding="utf-8").read()
assert src.count(OLD_DOC) == 1, "docstring 锚点异常"
assert src.count(OLD_CALL) == 1, "调用锚点异常"

# 手写白名单退场：改成按 __module__ 认本插件工具，漏一个不会丢能力
src = src.replace(OLD_DOC, NEW_DOC).replace(OLD_CALL, NEW_CALL)
block = re.search(r"    # 固定集之后的总机.*?\n    \)\n\n", src, re.S)
if block:
    src = src.replace(block.group(0), "    # 总机（2026-11-21）：工具名单由 tool_gateway 按模块自动认，\n"
                                      "    # 不再手写白名单——手写必然漏，漏一个就是凭空少一项能力。\n\n", 1)

shutil.copy2(MAIN, MAIN + ".bak_callmenu_%s" % TS)
io.open(MAIN, "w", encoding="utf-8", newline="\n").write(src)
py_compile.compile(MAIN, doraise=True)
print("OK call_tool 已有清单，白名单改为自动识别，编译通过")
