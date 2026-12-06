import ast
import os

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TARGETS = [
    (os.path.join(ROOT, "data", "plugins", "astrbot_plugin_shihai_behavior", "draw.py"),
     ("post_douyin", "douyin_gap", "douyin_ask")),
    (os.path.join(ROOT, "data", "plugins", "astrbot_plugin_shihai_behavior", "main.py"),
     ("revise_course",)),
]
for p, names in TARGETS:
    src = open(p, encoding="utf-8").read()
    tree = ast.parse(src)
    for n in ast.walk(tree):
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name in names:
            doc = ast.get_docstring(n) or ""
            print("===== %s | %d 字符" % (n.name, len(doc)))
            print(doc)
            print("--- end ---")
