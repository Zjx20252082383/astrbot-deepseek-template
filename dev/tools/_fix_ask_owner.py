import pathlib
import py_compile

p = pathlib.Path(r"E:\Users\zjx\Desktop\deepseek接QQ小号\data\plugins\astrbot_plugin_shihai_behavior\main.py")
s = p.read_text(encoding="utf-8")
old = "拿不准就先把清单摆给鑫鑫看。"
new = "查不到就照清单自己重挑，不用问人。"
n = s.count(old)
if n != 1:
    raise SystemExit("命中 %d 次，未改动" % n)
p.write_text(s.replace(old, new, 1), encoding="utf-8", newline="\n")
py_compile.compile(str(p), doraise=True)
print("已去掉“先问鑫鑫”的措辞，编译通过")
