# -*- coding: utf-8 -*-
"""直读 draw.py 里的 _digest_look / _UI_NOISE 源码，脱离 AstrBot 验行为。

用户规矩：改状态/展示逻辑不靠「重启后看现象」，要能直接读值断言。
这里用 ast 抽出真实函数体（不是另抄一份），所以测的就是线上那份代码。
"""
import ast
import pathlib
import re
import sys

DRAW = pathlib.Path(r"E:\Users\zjx\Desktop\deepseek接QQ小号"
                    r"\data\plugins\astrbot_plugin_shihai_behavior\draw.py")

src = DRAW.read_text(encoding="utf-8")
tree = ast.parse(src)

assign_node = func_node = None
for cls in [n for n in tree.body if isinstance(n, ast.ClassDef)]:
    for b in cls.body:
        if isinstance(b, ast.Assign) and getattr(b.targets[0], "id", "") == "_UI_NOISE":
            assign_node = b
        if isinstance(b, ast.FunctionDef) and b.name == "_digest_look":
            func_node = b
if not (assign_node and func_node):
    print("FAIL 找不到 _UI_NOISE / _digest_look")
    sys.exit(1)

mod = ast.Module(body=[assign_node, func_node], type_ignores=[])
ns = {"re": re}
exec(compile(mod, str(DRAW), "exec"), ns)


class Stub:
    _UI_NOISE = ns["_UI_NOISE"]
    _digest_look = ns["_digest_look"]


# 2026-11-19 17:20 那次真实 OCR 输出（两屏都是这一堆界面词）
NAV_WORDS = ["NEW", "抖音精选", "Q搜索", "搜索你感兴趣的内容", "充钻石 客户端",
             "壁纸", "通知", "消息", "投稿", "精选", "全部", "公开课", "游戏",
             "二次元", "音乐", "影视", "美食", "知识", "小剧场"]
REAL_TITLE = "自制原创AI剧《和樱花妹互换身体的日常》第二集：说话就说话怎么还动起了手呢 #libTV"

cases = [
    ("全是界面词", {"ok": True, "texts": NAV_WORDS},
     "（OCR 只读到界面文字，没读到标题——标题看上面列出的）"),
    ("界面词+真标题", {"ok": True, "texts": NAV_WORDS + [REAL_TITLE]},
     REAL_TITLE),
    ("识别失败", {"ok": False, "error": "timeout"}, "（识别失败：timeout）"),
    ("空", {}, "（没识别）"),
]

fail = 0
for name, look, expect in cases:
    got = Stub()._digest_look(look)
    ok = got == expect if name != "界面词+真标题" else (expect in got and "抖音精选" not in got)
    print(("PASS" if ok else "FAIL"), name, "->", got[:70])
    fail += 0 if ok else 1

print("ALL_PASS" if not fail else f"FAILED={fail}")
sys.exit(0 if not fail else 2)
