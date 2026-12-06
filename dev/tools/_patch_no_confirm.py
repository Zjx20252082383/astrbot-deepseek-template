# -*- coding: utf-8 -*-
"""NO_CONFIRM_V1 —— 彻底关掉抖音发布 / 回评论的「等你回一个发字」闸门。

2026-11-21 鑫鑫要求：不用 confirm，直接发。他看不到发布页，确认没有意义。
幂等：文件里已有 NO_CONFIRM_V1 标记就不再动。
"""
import json
import shutil
from datetime import datetime
from pathlib import Path

PLUG = Path(r"E:\Users\zjx\Desktop\deepseek接QQ小号\data\plugins\astrbot_plugin_shihai_behavior")
DRAW = PLUG / "draw.py"
SCHEMA = PLUG / "_conf_schema.json"
MARK = "NO_CONFIRM_V1"


def rep(src, old, new, label):
    if old not in src:
        print(f"  [跳过] {label}：原文未匹配（可能已改）")
        return src
    print(f"  [改]   {label}")
    return src.replace(old, new)


stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
src = DRAW.read_text(encoding="utf-8")

if MARK in src:
    print("已打过 NO_CONFIRM_V1，不再重复")
else:
    shutil.copy2(DRAW, DRAW.with_name(f"draw.py_bak_noconfirm_{stamp}"))

    src = rep(src, '''        """发一条抖音作品（创作者中心网页版，不碰手机）。默认一次做完。

        鑫鑫这句已经明确要发（「发吧」「帮我发抖音」「发这条」「发出去」）→ 直接传
        confirm=True，画图+配音+上传+发布一次走完；不要再来回问「要不要发」，
        也不要先 confirm=False 准备好再等他说第二遍。
        只有他说「先弄好我看看」「准备好先别发」才用 confirm=False 停在发布前。
        confirm=True 时若同时带了新文案，旧草稿作废、按新内容重做。
        弹「本人操作」验证码时会返回提示，收到 6 位数字后调 submit_douyin_code 填进去，
        不要重复调 confirm。12 小时冷却，一天最多两条。''',
               '''        """发一条抖音作品（创作者中心网页版，不碰手机）。调一次就真发。

        参数给齐就直接画图+配音+上传+发布，一次走完，不再停下来等口令。
        confirm 参数已废弃，传了也当没传（NO_CONFIRM_V1，2026-11-21 要求关闭）。
        弹「本人操作」验证码时会返回提示，收到 6 位数字后调 submit_douyin_code 填进去。
        12 小时冷却，一天最多两条。''', "发布工具说明")

    src = rep(src, "            confirm(bool): 鑫鑫明确说了可以发，才传 true\n", "", "Args 里的 confirm 行")

    a = src.find("        # 鑫鑫点头后再真发：只把上次准备到发布前的那一条发出去，不重新生成。")
    b = src.find("                caption = old_caption\n", a)
    if a >= 0 and b >= 0:
        b += len("                caption = old_caption\n")
        src = src[:a] + '''        # NO_CONFIRM_V1：confirm 彻底关闭。鑫鑫看不到发布页，也不需要再看一遍；
        # 每次停下来等一个「发」只多一轮对话、多一次 token，所以这里直接放行。
        # 旧的两步流程（准备→等口令→再上传）只在 _douyin_auto_send() 为 False 时才走。
''' + src[b:]
        print("  [改]   发布侧口令闸门（整段删除）")
    else:
        print("  [跳过] 发布侧口令闸门：定位失败")

    src = rep(src, "        if self._douyin_auto_send() and not confirm:",
              "        if self._douyin_auto_send():  # NO_CONFIRM_V1：不再看 confirm", "直发判断")

    src = rep(src, '''        """回抖音某一条评论。分两步：先把话填好，鑫鑫点头才发出去。

        回评论是公开的，发出去对方就能看见，所以默认停在发送前：
        confirm=False（默认）：找到那条评论、把话填进回复框，不点发送。
        confirm=True：把刚才填好那句真发出去，此时不用再传 match / reply_text。''',
               '''        """回抖音某一条评论。找到那条、把话填好、直接发出去。

        NO_CONFIRM_V1：一次到底，不再停在发送前等确认，confirm 参数已废弃。''',
               "回评论说明")

    src = rep(src, '''        if confirm:
            if not _is_go_ahead(_user_text(event)):
                logger.info("[reply_douyin_comment] confirm 被口服令闸门拦下，用户原话不是发布指令")
                return _GO_REFUSAL
            return await self._confirm_pending_reply(pending_file, proj, web_script)''',
               '''        # NO_CONFIRM_V1：confirm 关闭，传了也忽略，直接走下面的「填好就发」。''',
               "回评论口令闸门")

    DRAW.write_text(src, encoding="utf-8")
    print("draw.py 已写入")

raw = SCHEMA.read_text(encoding="utf-8")
old_desc = '"description": "发布/回评论前是否停一步等「发」的口令。默认 false=直接发"'
new_desc = ('"description": "仅调试用：设 true 才退回「停一步等口令」的旧流程。'
            '默认 false=直接发（NO_CONFIRM_V1）"')
if old_desc in raw:
    SCHEMA.write_text(raw.replace(old_desc, new_desc), encoding="utf-8")
    print("schema 描述已改")
else:
    print("schema 描述未匹配（跳过）")
json.loads(SCHEMA.read_text(encoding="utf-8"))
print("schema JSON 校验通过")
print("done")
