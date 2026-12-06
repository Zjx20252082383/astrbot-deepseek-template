# -*- coding: utf-8 -*-
"""GROUP_MSG_V6：群目标只认十位群号，彻底废掉"场景1/2/3"。

12:52 的现场：鑫鑫让她去"家人群"冒个泡，她传出的是
    使用工具：send_group_msg，参数：{'group': '场景1', 'text': '中午好呀，都吃饭了没有？'}
因为在她脑子里有两套东西同名不同义：
  - 工具参数叫「场景1/2/3」
  - 群名又叫「软创赛实验场景1/2/3」
"1"到底是第一个群还是"软创赛实验场景1"？只要这两套还在，就永远会撞。
所以：只接受十位群号。填错就把对照表原样拍回去，让她照抄数字。
"""
from pathlib import Path
import shutil
import time
import py_compile

MAIN = Path(r"E:\Users\zjx\Desktop\deepseek接QQ小号\data\plugins\astrbot_plugin_shihai_behavior\main.py")
src = MAIN.read_text(encoding="utf-8")
if "GROUP_MSG_V6" in src:
    print("已打过 GROUP_MSG_V6")
    raise SystemExit(0)

shutil.copy2(MAIN, MAIN.with_name(MAIN.name + "_bak_gmsg6_" + time.strftime("%Y%m%d_%H%M%S")))

# ---- A. 模块级解析函数（能被单独抽出来测，不依赖 astrbot）
OLD_A = '''def _with_stamp(text: str, stamp: str = "") -> tuple:'''
NEW_A = '''# GROUP_MSG_V6：群目标只认十位群号。
# 教训：工具参数叫"场景1/2/3"，群名又叫「软创赛实验场景1/2/3」——两套编号同形不同义。
# 她 12:52 被要求去"家人群"，填的是 '场景1'，因为"1"在她脑子里就是第一个群。
# 只要还允许填"场景2"这种说法就必然再撞。所以编号匹配和群名匹配全部删掉。
def resolve_group_target(raw, whitelist, names=None):
    """只接受十位群号。返回 (gid, 错误文案)。"""
    s = re.sub(r"\\s+", "", str(raw or ""))
    if s.isdigit() and len(s) == 10 and s in (whitelist or {}):
        return s, ""
    known = dict(names or {})
    rows = []
    for gid, wname in (whitelist or {}).items():
        rows.append("- %s → %s" % (gid, known.get(gid) or wname))
    err = ("我只能按十位群号发，别的写法我不猜——「%s」我没法确定是哪个群。\\n"
           "能发的就这三个，照抄前面的数字重发一次：\\n%s"
           % ((str(raw or "").strip() or "空"), "\\n".join(rows)))
    return "", err


def _with_stamp(text: str, stamp: str = "") -> tuple:'''
assert OLD_A in src, "A 锚点没找到"
src = src.replace(OLD_A, NEW_A, 1)

# ---- B. 换掉原来的模糊解析块
OLD_B = '''        # 目的地严格解析：场景1/2/3、1/2/3、十位群号、群名全称。
        # 原来的模糊匹配（g[-1:] in v）会让填错也"发成功"，她 12:24 两次都填了场景1。
        raw = re.sub(r"\\s+", "", str(group or ""))
        gid = ""
        _SCENE = {"1": "900000002", "2": "900000001", "3": "900000003"}
        if raw in self.GROUP_MSG_WHITELIST:
            gid = raw
        else:
            d = re.sub(r"\\D", "", raw)
            if d in _SCENE and len(d) <= 2:
                gid = _SCENE[d]
            else:
                _rn = re.sub(r"\\s", "", raw)
                for k, v in self.GROUP_MSG_WHITELIST.items():
                    if _rn and (_rn == v or v in _rn or _rn in v):
                        gid = k
                        break
        if not gid:
            return ("只能发到「软创赛实验场景1/2/3」这三个群，"
                    f"「{group or '空'}」不在名单里。")'''
NEW_B = '''        # 目的地只认十位群号（GROUP_MSG_V6）。编号、群名、语义标签一律不猜。
        gid, _gerr = resolve_group_target(
            group, self.GROUP_MSG_WHITELIST, self._load_group_names())
        if not gid:
            return _gerr'''
assert OLD_B in src, "B 锚点没找到"
src = src.replace(OLD_B, NEW_B, 1)

# ---- C. 参数说明只说号码
OLD_C = '''        Args:
            group(string): 场景1 / 场景2 / 场景3，或直接填十位群号
            text(string): 要说的话，一两句，别像发公告；群里不提真名'''
NEW_C = '''        Args:
            group(string): 十位群号，原样抄数字（比如 900000001）。不许写"场景1"，也不许写群名或"家人群"这种说法——那些一律当没听懂，直接退回让你重填。
            text(string): 要说的话，一两句，别像发公告；群里不提真名'''
assert OLD_C in src, "C 锚点没找到"
src = src.replace(OLD_C, NEW_C, 1)

MAIN.write_text(src, encoding="utf-8", newline="\n")
py_compile.compile(str(MAIN), doraise=True)
now = MAIN.read_text(encoding="utf-8")
print("语法通过")
print("标记:", now.count("GROUP_MSG_V6"), "| 解析调用:", now.count("resolve_group_target("))
print("残留 _SCENE:", now.count("_SCENE"))
