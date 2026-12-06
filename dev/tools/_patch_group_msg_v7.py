# -*- coding: utf-8 -*-
"""GROUP_MSG_V7：只说群名或群号，删掉"场景N"这套第三命名。

鑫鑫的原话："记当下的群号群名就行了呀"。
从协议端缓存取到的真实群名（snowluma_identity.db 的 groups 表）：
  900000002 → 软创赛实验场景1（5 人）
  900000001  → 软创赛实验场景2（4 人）
  900000003 → 场景3（5 人）
所以"软创赛实验场景2"就是真名，不需要我再发明"场景2"这种编号叫法。
改法：认群名（完全相等）或群号；别的说法一律不猜，回那句三行。
"""
from pathlib import Path
import json
import shutil
import time
import py_compile

MAIN = Path(r"E:\Users\zjx\Desktop\deepseek接QQ小号\data\plugins\astrbot_plugin_shihai_behavior\main.py")
src = MAIN.read_text(encoding="utf-8")
if "GROUP_MSG_V7" in src:
    print("已打过 GROUP_MSG_V7")
    raise SystemExit(0)

shutil.copy2(MAIN, MAIN.with_name(MAIN.name + "_bak_gmsg7_" + time.strftime("%Y%m%d_%H%M%S")))

# ---- A. 白名单用真名（第三个群真名就叫"场景3"）
OLD_A = '''    GROUP_MSG_WHITELIST = {
        "900000002": "软创赛实验场景1",
        "900000001": "软创赛实验场景2",
        "900000003": "软创赛实验场景3",
    }'''
NEW_A = '''    # 名字取自协议端缓存（snowluma_identity.db / groups 表），就是 QQ 上显示的原文
    GROUP_MSG_WHITELIST = {
        "900000002": "软创赛实验场景1",
        "900000001": "软创赛实验场景2",
        "900000003": "场景3",
    }'''
assert OLD_A in src, "白名单锚点没找到"
src = src.replace(OLD_A, NEW_A, 1)

# ---- B. 解析：认群名或群号
start = src.index("def resolve_group_target(")
end = src.index('    return "", err', start) + len('    return "", err')
OLD_FN = src[start:end]
NEW_FN = '''def resolve_group_target(raw, whitelist, names=None):
    """接受群名原文或群号。返回 (gid, 错误文案)。GROUP_MSG_V7"""
    s = re.sub(r"\\s+", "", str(raw or ""))
    known = dict(names or {})
    table = {gid: (known.get(gid) or wname) for gid, wname in (whitelist or {}).items()}
    if s and s.isdigit() and s in (whitelist or {}):
        return s, ""
    for gid, name in table.items():
        if s and (s == name or s == (known.get(gid) or "")):
            return gid, ""
    rows = ["%s（%s）" % (name, gid) for gid, name in table.items()]
    err = ("哪个群？写群名或群号都行，就这三个：\\n"
           + "\\n".join("- " + r for r in rows))
    return "", err'''
assert "GROUP_MSG_V6" in OLD_FN, "抓到的函数不是 V6 版本"
src = src[:start] + NEW_FN + src[end:]

# ---- C. 参数说明
OLD_C = '''            group(string): 群号，原样抄数字（9 位或 10 位，比如 900000001）。不许写"场景1"，也不许写群名或"家人群"这种说法——那些一律当没听懂，直接退回让你重填。'''
NEW_C = '''            group(string): 群名或群号，照抄就行：软创赛实验场景1 / 软创赛实验场景2 / 场景3，或者对应的 900000002 / 900000001 / 900000003。'''
assert OLD_C in src, "参数说明锚点没找到"
src = src.replace(OLD_C, NEW_C, 1)

MAIN.write_text(src, encoding="utf-8", newline="\n")
py_compile.compile(str(MAIN), doraise=True)

# ---- D. 顺手把真群名落到 group_names.json（不用等收群消息）
names_file = MAIN.parents[3] / "data" / "plugin_data" / "shihai" / "group_names.json"
names = {"900000002": "软创赛实验场景1",
         "900000001": "软创赛实验场景2",
         "900000003": "场景3"}
names_file.parent.mkdir(parents=True, exist_ok=True)
names_file.write_text(json.dumps(names, ensure_ascii=False, indent=1), encoding="utf-8")

print("语法通过")
print("标记:", MAIN.read_text(encoding="utf-8").count("GROUP_MSG_V7"))
print("已写真名:", names_file)
