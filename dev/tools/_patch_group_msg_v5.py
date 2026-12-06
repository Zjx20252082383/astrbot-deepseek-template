# -*- coding: utf-8 -*-
"""GROUP_MSG_V5：群发加一道"听众闸"。

现场（12:24:24 日志原文）：
  使用工具：send_group_msg，参数：{'group': '场景1', 'text': '哦，是我把人认错了，
  还当里面都是跟你一起做软创赛的。那我这边就不拿比赛的事去烦他们了。'}
这句话是跟她主人解释的——"跟你一起""我这边"句句对着鑫鑫说，群里的人听不懂。
工具只看"发哪个群"，从来不看"这话是说给谁听的"，所以这道闸得补上。
"""
from pathlib import Path
import shutil
import time
import py_compile

MAIN = Path(r"E:\Users\zjx\Desktop\deepseek接QQ小号\data\plugins\astrbot_plugin_shihai_behavior\main.py")
src = MAIN.read_text(encoding="utf-8")
if "GROUP_MSG_V5" in src:
    print("已打过 GROUP_MSG_V5")
    raise SystemExit(0)

shutil.copy2(MAIN, MAIN.with_name(MAIN.name + "_bak_gmsg5_" + time.strftime("%Y%m%d_%H%M%S")))

# ---- A. 类常量：只有对着一个人说的话才会出现的句式
OLD_A = '''    # 按群独立计时，30 秒：12:22 发过场景1 后，12:23 想去场景2 不该被拦。'''
NEW_A = '''    # GROUP_MSG_V5：只有"对着一个人说话"才会出现的句式。
    # 群里公开说话不该出现"跟你""我这边""咱俩"——那是在向某一个人解释，
    # 发到群里等于把私聊掏出来给所有人看。
    _PRIVATE_AUDIENCE_RE = re.compile(
        r"(跟你一起|跟你讲|跟你说|跟你解释|跟你交代|你让我|你让我说|你说过"
        r"|你刚|你刚才|你上次|咱俩|我们俩|我这边|向你|回答你|告诉你|跟你说过)")
    # 按群独立计时，30 秒：12:22 发过场景1 后，12:23 想去场景2 不该被拦。'''
assert OLD_A in src, "A 锚点没找到"
src = src.replace(OLD_A, NEW_A, 1)

# ---- B. 清洗后立刻校验听众
OLD_B = '''        from .dafeiyu_core import sanitize_meta_lines
        text = sanitize_meta_lines((text or "").strip())'''
NEW_B = '''        from .dafeiyu_core import sanitize_meta_lines
        text = sanitize_meta_lines((text or "").strip())
        if not text:
            return "内容是空的，没发。"
        # GROUP_MSG_V5：听众闸。先问一句"这话是说给谁听的"再发。
        if self._PRIVATE_AUDIENCE_RE.search(text):
            return ("这句是跟鑫鑫说的话，不是给群里的人听的——里面是对着他一个人讲的口吻。"
                    "要回他就在私聊里直接说，别用这个工具往群里转；"
                    "真要在群里公开说，换成对着大家的一句。")'''
assert OLD_B in src, "B 锚点没找到"
src = src.replace(OLD_B, NEW_B, 1)

# ---- C. 工具说明里把这条铁律摆到最前
OLD_C = '''        """往你也在的那三个群里发一句话（名单外一律不发）。

        三个群的群名和群号'''
NEW_C = '''        """往你也在的那三个群里发一句话（名单外一律不发）。

        这个工具只做一件事：对群里所有人说一句公开的话。
        凡是给鑫鑫的——解释、道歉、汇报、商量——都直接说话，不要用这个工具，
        你的话本来就只回到你俩的私聊窗口。把跟他说的话转进群里，等于当众念私聊。
        发之前先问自己：这句是给"群里的人"听的，还是给"鑫鑫"听的？拿不准就别发。

        三个群的群名和群号'''
assert OLD_C in src, "C 锚点没找到"
src = src.replace(OLD_C, NEW_C, 1)

MAIN.write_text(src, encoding="utf-8", newline="\n")
py_compile.compile(str(MAIN), doraise=True)
now = MAIN.read_text(encoding="utf-8")
print("语法通过")
print("标记:", now.count("GROUP_MSG_V5"))

