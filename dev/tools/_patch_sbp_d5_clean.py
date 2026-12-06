"""D5 收尾：清掉 _group_label 注释与白名单常量里的旧群名。"""

import pathlib
import py_compile

P = pathlib.Path(r"E:\Users\zjx\Desktop\deepseek接QQ小号\data\plugins\astrbot_plugin_shihai_behavior\main.py")
s = P.read_text(encoding="utf-8")

OLD_DOC = '''        她界面上看到的是群名「软创赛实验场景2」，上下文里给的却是 900000001，
        两个数对不上就等于没有归属信息——12:24 把招呼发进队员群就是这么来的。
        凡是往 prompt 或返回值里写群的地方，一律用这个名字（号码）的形式。'''
NEW_DOC = '''        她界面上看到的是群名，上下文里给的却是群号，两个对不上就等于没有归属信息——
        12:24 把招呼发进错群就是这么来的。
        凡是往 prompt 或返回值里写群的地方，一律用这个名字（号码）的形式，名字从注册表现查。'''

OLD_WL = '''        "900000002": "软创赛实验场景1",
        "900000001": "软创赛实验场景2",'''
NEW_WL = '''        "900000002": "软创赛2027",
        "900000001": "家人群",'''

for tag, old, new in (("label-doc", OLD_DOC, NEW_DOC), ("whitelist", OLD_WL, NEW_WL)):
    n = s.count(old)
    assert n == 1, "%s 命中 %d 次" % (tag, n)
    s = s.replace(old, new, 1)
    print("ok  " + tag)

tmp = P.with_suffix(".py.tmp")
tmp.write_text(s, encoding="utf-8", newline="\n")
py_compile.compile(str(tmp), doraise=True)
tmp.replace(P)
print("已落盘 %d 字节" % P.stat().st_size)
