"""给 main.py 加一个固定「总机」工具 call_tool（schema 很小，能力不丢）。"""

import io
import py_compile
import shutil
import time

MAIN = (r"E:\Users\zjx\Desktop\deepseek接QQ小号\data\plugins"
        r"\astrbot_plugin_shihai_behavior\main.py")
TS = time.strftime("%Y%m%d_%H%M")

ANCHOR = "    def _roster_of(self, scene: str) -> str:"

BLOCK = '''    # 固定集之后的总机（2026-11-21）：没下发的工具靠它按名字调，
    # 这样工具块可以钉死进缓存，能力又不用真的砍掉。
    GATEWAY_NAMES = frozenset((
        "add_sticker", "behavior_list", "behavior_tune", "check_likes",
        "clone_tts", "commitment_delete", "commitment_list", "commitment_update",
        "cover_audio", "cover_song_by_name", "dafeiyu_draw", "dafeiyu_get_mood",
        "dafeiyu_sing", "delete_future_task", "douyin_ask", "douyin_gap",
        "get_weather_meme", "list_future_tasks", "list_my_groups",
        "memory_remember", "poke", "post_douyin", "qq_list_feeds",
        "qq_set_signature", "read_douyin_comments", "read_diary",
        "recall_transcript", "remember_commitment", "reply_douyin_comment",
        "revise_course", "send_sticker", "send_voice", "share_webpage_snapshot",
        "shihai_get_state", "shihai_inject_emotion", "shihai_recall",
        "shihai_tune", "submit_douyin_code", "task_ignore", "travel_plan",
        "tune_cover_params", "write_diary",
    ))

    @filter.llm_tool("call_tool")
    async def call_tool(self, event: AstrMessageEvent, name: str = "",
                        args: str = "{}"):
        """调一个这轮没直接给你的工具。

        只在「需要的能力不在手边」时用；参数写成一个 JSON 对象。
        工具名写错会回一句没有这个工具，别改名硬试。

        Args:
            name(string): 工具名，例如 send_voice、cover_song_by_name、poke
            args(string): JSON 参数对象，例如 {"text": "晚安"}；没参数就写 {}
        """
        from .modules.tool_gateway import dispatch, parse_args

        return await dispatch(self, (name or "").strip(), parse_args(args),
                             self.GATEWAY_NAMES, event)

'''

src = io.open(MAIN, encoding="utf-8").read()
assert src.count(ANCHOR) == 1, "锚点不唯一"
assert 'GATEWAY_NAMES' not in src, "已经加过了"
src = src.replace(ANCHOR, BLOCK + ANCHOR, 1)
shutil.copy2(MAIN, MAIN + ".bak_calltool_%s" % TS)
io.open(MAIN, "w", encoding="utf-8", newline="\n").write(src)
py_compile.compile(MAIN, doraise=True)
print("OK 已加 call_tool 总机，编译通过")
