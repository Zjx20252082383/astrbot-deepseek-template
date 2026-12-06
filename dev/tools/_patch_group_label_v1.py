# -*- coding: utf-8 -*-
"""GROUP_LABEL_V1：让「群名」和「群号」在所有地方成对出现。

现场：鑫鑫说"她发消息看群名，记的却是群号，所以发错了"。
代码事实：他私聊/群聊注入的群块标题是 `—— 群 900000002（最近在聊） ——`，
只有群号、没有群名；而 send_group_msg 返回值里只有群名、没有群号。
两边各说各话，她手里始终没有一张"名字↔号码"的对照表，只能按最近一次
用过的那个群号去试。
"""
from pathlib import Path
import shutil
import time
import py_compile

MAIN = Path(r"E:\Users\zjx\Desktop\deepseek接QQ小号\data\plugins\astrbot_plugin_shihai_behavior\main.py")
src = MAIN.read_text(encoding="utf-8")
if "GROUP_LABEL_V1" in src:
    print("已打过 GROUP_LABEL_V1")
    raise SystemExit(0)

shutil.copy2(MAIN, MAIN.with_name(MAIN.name + "_bak_glabel_" + time.strftime("%Y%m%d_%H%M%S")))

# ---- A. 统一的「群名（群号）」标签方法
OLD_A = "    def _group_recent_block(self, origin: str, minutes: int = 90,"
NEW_A = '''    def _group_label(self, gid) -> str:
        """群名和群号一起写。GROUP_LABEL_V1

        她界面上看到的是群名「软创赛实验场景2」，上下文里给的却是 900000001，
        两个数对不上就等于没有归属信息——12:24 把招呼发进队员群就是这么来的。
        凡是往 prompt 或返回值里写群的地方，一律用这个名字（号码）的形式。
        """
        g = str(gid or "")
        name = (getattr(self, "GROUP_MSG_WHITELIST", {}) or {}).get(g, "")
        return f"{name}（{g}）" if name else g

    def _group_recent_block(self, origin: str, minutes: int = 90,'''
assert OLD_A in src, "A 锚点没找到"
src = src.replace(OLD_A, NEW_A, 1)

# ---- B. 多群块的群标题
OLD_B = '''                lines.append(f"—— 群 {gid}（{tag}） ——")'''
NEW_B = '''                lines.append(
                    f"—— 群 {self._group_label(gid)}（{tag}） ——")'''
assert OLD_B in src, "B 锚点没找到"
src = src.replace(OLD_B, NEW_B, 1)

# ---- C. 单群块标题（群聊 / 私聊两处）
OLD_C1 = '''            lines = ["【群里刚才在聊（你没被点到时的原话）】"]'''
NEW_C1 = '''            lines = [f"【群里刚才在聊（{self._group_label(ids[0])}，"
                     f"你没被点到时的原话）】"]'''
assert OLD_C1 in src, "C1 锚点没找到"
src = src.replace(OLD_C1, NEW_C1, 1)

OLD_C2 = '''            lines = ["【你待的群里刚才在聊（这是群里的原话，不是咱俩私聊的）】"]'''
NEW_C2 = '''            lines = [f"【你待的群里刚才在聊（{self._group_label(ids[0])}，"
                     f"这是群里的原话，不是咱俩私聊的）】"]'''
assert OLD_C2 in src, "C2 锚点没找到"
src = src.replace(OLD_C2, NEW_C2, 1)

# ---- D. 工具说明里补名字↔号码对照表
OLD_D = '''        三个群各是谁，发之前先对清楚：
        场景1 = 软创赛队员群，只有和鑫鑫一起做软创赛的队友，不谈家事、不叫别人名字；
        场景2 = 家里人，鑫鑫的姐姐和弟弟 Echo 在，他们不参与软创赛，别提比赛；
        场景3 = 第三个实验群，成员没说明，只说场面话。'''
NEW_D = '''        三个群的群名和群号（界面上显示的是群名，你上下文里记到的是群号，对不上就照这张表查）：
        软创赛实验场景1 = 900000002，队员群，只有和鑫鑫一起做软创赛的队友，不谈家事、不叫别人名字；
        软创赛实验场景2 = 900000001，家里人，鑫鑫的姐姐和弟弟 Echo 在，他们不参与软创赛，别提比赛；
        软创赛实验场景3 = 900000003，第三个实验群，成员没说明，只说场面话。'''
assert OLD_D in src, "D 锚点没找到"
src = src.replace(OLD_D, NEW_D, 1)

# ---- E. 匹配容忍空格；返回值和冷却提示都带上群号
OLD_E1 = '''                for k, v in self.GROUP_MSG_WHITELIST.items():
                    if raw and (raw == v or v in raw):
                        gid = k
                        break'''
NEW_E1 = '''                _rn = re.sub(r"\\s", "", raw)
                for k, v in self.GROUP_MSG_WHITELIST.items():
                    if _rn and (_rn == v or v in _rn or _rn in v):
                        gid = k
                        break'''
assert OLD_E1 in src, "E1 锚点没找到"
src = src.replace(OLD_E1, NEW_E1, 1)

OLD_E2 = '''            return f"这个群刚发过，{left} 秒后再说；另外两个群不受影响。"'''
NEW_E2 = '''            return (f"「{self.GROUP_MSG_WHITELIST[gid]}」刚发过，{left} 秒后再说；"
                    f"另外两个群（场景1、场景3）不受影响。")'''
assert OLD_E2 in src, "E2 锚点没找到"
src = src.replace(OLD_E2, NEW_E2, 1)

OLD_E3 = '''        return f"发到「{self.GROUP_MSG_WHITELIST[gid]}」了。"'''
NEW_E3 = '''        return f"发到「{self._group_label(gid)}」了。"'''
assert OLD_E3 in src, "E3 锚点没找到"
src = src.replace(OLD_E3, NEW_E3, 1)

MAIN.write_text(src, encoding="utf-8", newline="\n")
py_compile.compile(str(MAIN), doraise=True)
now = MAIN.read_text(encoding="utf-8")
print("语法通过")
print("标记:", now.count("GROUP_LABEL_V1"))
print("_group_label 调用处:", now.count("self._group_label("))
