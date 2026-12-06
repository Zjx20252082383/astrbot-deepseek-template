# -*- coding: utf-8 -*-
"""补群语义（GROUP_MSG_V3）：让她知道三个群各是谁。

现场：12:24 鑫鑫说"那里面都是我的弟弟姐姐"，她转头把招呼发进了场景1（队员群）——
因为工具说明里只有"软创赛实验场景1/2/3"三个编号，没有"这个群里是谁"。
"""
from pathlib import Path
import shutil
import time
import py_compile

MAIN = Path(r"E:\Users\zjx\Desktop\deepseek接QQ小号\data\plugins\astrbot_plugin_shihai_behavior\main.py")
src = MAIN.read_text(encoding="utf-8")
if "GROUP_MSG_V3" in src:
    print("已打过 GROUP_MSG_V3")
    raise SystemExit(0)

shutil.copy2(MAIN, MAIN.with_name(MAIN.name + "_bak_gmsg3_" + time.strftime("%Y%m%d_%H%M%S")))

OLD_MAP = '''    GROUP_MSG_WHITELIST = {
        "900000002": "软创赛实验场景1",
        "900000001": "软创赛实验场景2",
        "900000003": "软创赛实验场景3",
    }'''
NEW_MAP = '''    GROUP_MSG_WHITELIST = {
        "900000002": "软创赛实验场景1",
        "900000001": "软创赛实验场景2",
        "900000003": "软创赛实验场景3",
    }
    # 每个群里是谁、该聊什么。2026-11-21 12:24 她把"跟弟弟姐姐打招呼"
    # 发进了场景1 的队员群，就是因为这里原来只有编号、没有归属。GROUP_MSG_V3
    GROUP_MSG_SCENE_NOTE = {
        "900000002": "软创赛队员群：只有和鑫鑫一起做软创赛的队友，不谈家事、不叫别人名字",
        "900000001": "家里人：鑫鑫的姐姐和弟弟 Echo 在，不参与软创赛，别提比赛",
        "900000003": "第三个实验群：成员没说明，只说场面话",
    }'''
assert OLD_MAP in src, "白名单锚点没找到"
src = src.replace(OLD_MAP, NEW_MAP, 1)

OLD_DOC = '''        """往你也在的那三个群里发一句话（名单外一律不发）。

        什么时候用：想主动去群里冒个泡、接一句群里刚才的话，或者鑫鑫让你去说一声。
        名单之外的群不归你管，别去。

        Args:
            group(string): 场景1 / 场景2 / 场景3，或直接填十位群号
            text(string): 要说的话，一两句，别像发公告
        """'''
NEW_DOC = '''        """往你也在的那三个群里发一句话（名单外一律不发）。

        三个群各是谁，发之前先对清楚：
        场景1 = 软创赛队员群，只有和鑫鑫一起做软创赛的队友，不谈家事、不叫别人名字；
        场景2 = 家里人，鑫鑫的姐姐和弟弟 Echo 在，他们不参与软创赛，别提比赛；
        场景3 = 第三个实验群，成员没说明，只说场面话。
        什么时候用：想主动去群里冒个泡、接一句群里刚才的话，或者鑫鑫让你去说一声。
        名单之外的群不归你管，别去。拿不准该发哪个群，就先问鑫鑫，不要猜。

        Args:
            group(string): 场景1 / 场景2 / 场景3，或直接填十位群号
            text(string): 要说的话，一两句，别像发公告；群里不提真名
        """'''
assert OLD_DOC in src, "工具说明锚点没找到"
src = src.replace(OLD_DOC, NEW_DOC, 1)

MAIN.write_text(src, encoding="utf-8", newline="\n")
py_compile.compile(str(MAIN), doraise=True)
print("语法通过")
print("GROUP_MSG_V3:", "GROUP_MSG_V3" in MAIN.read_text(encoding="utf-8"))
print("场景说明条数:", MAIN.read_text(encoding="utf-8").count("GROUP_MSG_SCENE_NOTE"))
