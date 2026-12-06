"""量一下这次改的两个工具描述，schema 涨了还是降了（每轮永久成本）。"""

import ast

CUR = r"data\plugins\astrbot_plugin_shihai_behavior\main.py"
OLD = r"data\plugins\astrbot_plugin_shihai_behavior\main.py.bak_sbp_d5d6_20261121_1430"
TOOLS = ("send_group_msg", "list_my_groups")


def doc_len(path, name):
    src = open(path, encoding="utf-8").read()
    for n in ast.walk(ast.parse(src)):
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == name:
            args = [a.arg for a in n.args.args if a.arg != "self"]
            return len(ast.get_docstring(n) or ""), args
    return 0, []


for t in TOOLS:
    old_c, old_a = doc_len(OLD, t)
    new_c, new_a = doc_len(CUR, t)
    d = new_c - old_c
    print("%-18s 描述 %4d → %4d 字符（%+d，约 %+.0f token）｜参数 %s → %s"
          % (t, old_c, new_c, d, d * 0.64, old_a, new_a))
