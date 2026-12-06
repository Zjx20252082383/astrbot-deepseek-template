"""按需查名册的实测：输出多长、有没有漏真名、关系对不对。

不启动 AstrBot，直接把 main.py 里 _roster_of 的源码摘出来装进一个假类里跑。
"""

import ast
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PLUG = os.path.join(ROOT, "data", "plugins", "astrbot_plugin_shihai_behavior")
sys.path.insert(0, PLUG)

from scene_registry import load_registry, render_label  # noqa: E402
from scene_resolve import render_list, resolve  # noqa: E402

MAIN = os.path.join(PLUG, "main.py")
REG = os.path.join(ROOT, "data", "plugin_data", "shihai", "group_scenes.json")

src = open(MAIN, encoding="utf-8").read()
tree = ast.parse(src)
fn = next(n for n in ast.walk(tree)
          if isinstance(n, ast.FunctionDef) and n.name == "_roster_of")
code = ast.get_source_segment(src, fn)

ns = {
    "__file__": MAIN,
    "Path": __import__("pathlib").Path,
    "json": __import__("json"),
    "render_label": render_label,
    "sbp_resolve": resolve,
    "sbp_render_list": render_list,
    "self": None,
}


class Fake:
    def _sbp_registry(self):
        return R


Fake._roster_of = None
ns2 = dict(ns)
ns2["self"] = Fake()
body = "\n".join(code.splitlines()[1:])  # 只去掉 def 那一行，docstring 保留
exec("def _f(self, scene):\n" + body, ns2)
Fake._roster_of = ns2["_f"]

R = load_registry(REG)
Fake._sbp_registry = lambda self: R

PASS, FAIL = [], []


def check(c, m):
    (PASS if c else FAIL).append(m)


out = Fake()._roster_of("家人群")
check("家人群（900000001）" in out, "家人群被认出来")
check(out.count("- ") == 4, "列出 4 位成员")
check("＝鑫鑫的姐姐" in out, "姐姐的关系被带上")
check("＝鑫鑫的弟弟" in out, "弟弟的关系被带上")
check("（家人B）" not in out and "（本人）" not in out, "没漏真名")
check("不用背下来" in out, "提醒是当轮用的")

out2 = Fake()._roster_of("软创赛2027")
check("软创赛2027（900000002）" in out2, "第二个群能查")
check("郑" not in out2, "第二个群也没真名")

bad = Fake()._roster_of("场景2")
check("家人群（900000001）" in bad and "软创赛2027（900000002）" in bad,
      "查不到就贴清单，不猜")

for label, text in (("家人群", out), ("软创赛2027", out2)):
    print("%s → %d 字符（约 %.0f token），%d 行" %
          (label, len(text), len(text) * 0.64, len(text.splitlines())))

print("=" * 60)
for p in PASS:
    print("  PASS", p)
for f in FAIL:
    print("  FAIL", f)
print("合计 %d：PASS %d / FAIL %d" % (len(PASS) + len(FAIL), len(PASS), len(FAIL)))
sys.exit(1 if FAIL else 0)
