# -*- coding: utf-8 -*-
"""验证群聊"点名直通"判据：没 @ 她、但消息里在喊她名字/项目名时该不该接。

不启动 AstrBot：从 main.py 源码里抽出 _AMBIENT_NAME_WORDS 与
_ambient_name_hit 两个纯逻辑，exec 到空命名空间后跑样例。
"""
import ast
import textwrap
from pathlib import Path

MAIN = (Path(__file__).resolve().parents[2] /
        "data/plugins/astrbot_plugin_shihai_behavior/main.py")

FAIL = []


def check(name, cond, detail=""):
    print(("OK   " if cond else "FAIL ") + name + (("  " + detail) if detail else ""))
    if not cond:
        FAIL.append(name)


def load_logic():
    src = MAIN.read_text(encoding="utf-8")
    tree = ast.parse(src)
    words_src = fn_src = None
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef) and node.name == "ShihaiBehaviorPlugin":
            for item in node.body:
                if isinstance(item, ast.FunctionDef) and item.name == "_ambient_name_hit":
                    fn_src = textwrap.dedent(ast.get_source_segment(src, item))
                if isinstance(item, ast.Assign):
                    for t in item.targets:
                        if isinstance(t, ast.Name) and t.id == "_AMBIENT_NAME_WORDS":
                            words_src = ast.get_source_segment(src, item)
    return words_src, fn_src


class FakeCfg:
    def __init__(self, d=None):
        self.d = d or {}

    def get(self, k, v=None):
        return self.d.get(k, v)


def build(words_src, fn_src, cfg=None):
    ns = {}
    exec("class P:\n" + textwrap.indent(words_src, "    "), ns)
    exec(textwrap.dedent(fn_src), ns)          # 函数里的 self 由调用时绑定
    P = ns["P"]
    P.config = FakeCfg(cfg)
    fn = ns["_ambient_name_hit"]
    return P, fn


def hit(P, fn, text):
    return fn(P, text)


def main():
    words_src, fn_src = load_logic()
    if not words_src or not fn_src:
        print("FAIL 抽不到 _AMBIENT_NAME_WORDS / _ambient_name_hit")
        return 1
    P, fn = build(words_src, fn_src)

    check("默认词表含 小满", "小满" in P._AMBIENT_NAME_WORDS,
          str(P._AMBIENT_NAME_WORDS))
    check("默认词表含 识海", "识海" in P._AMBIENT_NAME_WORDS)

    check("问她的意见就算点名", hit(P, fn, "小满你觉得这样行吗") == "小满")
    check("只喊名字也命中", hit(P, fn, "小满") == "小满")
    check("项目词算点名", hit(P, fn, "识海那个短期上下文修好了没") == "识海")
    check("闲聊不命中", hit(P, fn, "今天中午吃啥") == "")
    check("超短闲聊不命中", hit(P, fn, "在吗") == "")
    check("空串不命中", hit(P, fn, "") == "")
    check("只有空白不命中", hit(P, fn, "   ") == "")

    # 配置追加词
    P2, fn2 = build(words_src, fn_src, {"ambient_name_words": ["小熵", "满哥"]})
    check("配置追加词生效", hit(P2, fn2, "满哥你看看这个") == "满哥")
    check("配置追加不影响默认词", hit(P2, fn2, "小满呢") == "小满")

    # 已知误报：词是子串时也会命中。记录在案，不当成 bug。
    check("子串误报已记录（小小满意→命中小满）",
          hit(P, fn, "这件衣服小小满意的") == "小满",
          "词表是子串匹配，误报可接受")
    # 两个词都在时返回词表顺序靠前的那个
    check("同时含两词返回词表首个",
          hit(P, fn, "小满做的识海") == "小满")

    print()
    if FAIL:
        print(f"失败 {len(FAIL)} 项: {FAIL}")
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
