import ast

P = (r"C:\Users\zjx\AppData\Local\Programs\Python\Python311"
     r"\Lib\site-packages\astrbot\builtin_stars\web_searcher\main.py")
src = open(P, encoding="utf-8").read()
for n in ast.walk(ast.parse(src)):
    if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name in (
            "web_search_bocha", "web_search_tavily", "web_search"):
        doc = ast.get_docstring(n) or ""
        print("===== %s | %d 字符" % (n.name, len(doc)))
        print(doc)
