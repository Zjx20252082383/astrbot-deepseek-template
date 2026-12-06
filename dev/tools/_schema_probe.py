# -*- coding: utf-8 -*-
"""用运行清单里的旧 schema 作骨架，按新 docstring 重算 post_douyin 的 schema 字符。

不做真实注册，只按「description 换掉、各参数 description 换成新 Args 里那段」重算，
口径与 toolbox._tool_schema_chars 一致（json.dumps 后数长度）。
"""
import ast
import json
import re
from pathlib import Path

ROOT = Path(r"E:\Users\zjx\Desktop\deepseek接QQ小号")
RUNTIME = ROOT / "data" / "plugin_data" / "astrbot_plugin_qq_toolbox" / "runtime_tools.json"
DRAW = ROOT / "plugins" / "astrbot_plugin_shihai_behavior" / "draw.py"

ARG_RE = re.compile(r"^\s{4,}([A-Za-z_][A-Za-z0-9_]*)\s*\([^)]*\)\s*:\s*(.+)$")


def schema_len(name, desc, params):
    return len(json.dumps({"name": name, "description": desc, "parameters": params},
                          ensure_ascii=False, default=str))


def main():
    tree = ast.parse(DRAW.read_text(encoding="utf-8"))
    doc = ""
    for n in ast.walk(tree):
        if isinstance(n, ast.AsyncFunctionDef) and n.name == "post_douyin":
            doc = ast.get_docstring(n) or ""
            break
    assert doc, "没读到新 docstring"

    # 新 docstring：Args: 之前是 description，之后每行是参数说明
    head, _, tail = doc.partition("Args:")
    new_desc = head.strip()
    new_args = {}
    cur = None
    for ln in tail.split("\n"):
        m = ARG_RE.match(ln)
        if m:
            cur = m.group(1)
            new_args[cur] = m.group(2).strip()
        elif cur and ln.strip() and ln.startswith(" " * 8):
            new_args[cur] += " " + ln.strip()
    print("新 description 字符:", len(new_desc))
    print("新参数说明:", {k: len(v) for k, v in new_args.items()})

    rows = json.load(open(RUNTIME, encoding="utf-8"))
    t = [x for x in rows if x["name"] == "post_douyin"][0]
    name, old_desc, params = t["name"], t.get("description", "") or "", t.get("parameters") or {}

    old_total = schema_len(name, old_desc, params)
    new_params = json.loads(json.dumps(params))  # deep copy
    props = new_params.get("properties") or {}
    swapped = 0
    for k, v in props.items():
        if k in new_args:
            v["description"] = new_args[k]
            swapped += 1
    new_total = schema_len(name, new_desc, new_params)

    print("\n旧 schema %d（description %d）" % (old_total, len(old_desc)))
    print("新 schema %d（description %d，替换参数 %d 个）"
          % (new_total, len(new_desc), swapped))
    print("省 %d 字符（%.1f%%）" % (old_total - new_total, 100.0 * (old_total - new_total) / old_total))
    print("折 token 约 %.0f（按 0.55 比例）" % ((old_total - new_total) * 0.55))


if __name__ == "__main__":
    main()
