# -*- coding: utf-8 -*-
"""验证群聊"不 @ 也接话"的判定逻辑。

不启动 AstrBot：从 main.py 源码里抽出 _grams_n 与 _AMBIENT_STOP 两个纯逻辑，
exec 到空命名空间后跑样例，验证"该接的接上、不该接的不动"。
"""
import ast
import sys
import textwrap
from pathlib import Path

MAIN = (Path(__file__).resolve().parents[1] /
        "data/plugins/astrbot_plugin_shihai_behavior/main.py")

FAIL = []


def check(name, cond, detail=""):
    print(("OK   " if cond else "FAIL ") + name + (("  " + detail) if detail else ""))
    if not cond:
        FAIL.append(name)


def load_logic():
    src = MAIN.read_text(encoding="utf-8")
    tree = ast.parse(src)
    fn_src = stop_src = None
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef) and node.name == "ShihaiBehaviorPlugin":
            for item in node.body:
                if isinstance(item, ast.FunctionDef) and item.name == "_grams_n":
                    fn_src = textwrap.dedent(ast.get_source_segment(src, item))
                if isinstance(item, ast.Assign):
                    for t in item.targets:
                        if isinstance(t, ast.Name) and t.id == "_AMBIENT_STOP":
                            stop_src = ast.get_source_segment(src, item)
    return src, fn_src, stop_src


def main():
    src, fn_src, stop_src = load_logic()
    if not fn_src or not stop_src:
        print("FAIL 抽不到 _grams_n / _AMBIENT_STOP")
        return 1

    ns = {}
    exec(compile(textwrap.dedent(stop_src), "<stop>", "exec"), ns)
    exec(compile(fn_src, "<grams>", "exec"), ns)
    grams_n = ns["_grams_n"]
    stop = ns["_AMBIENT_STOP"]

    def overlap(a, b, n=3):
        return len((grams_n(a, n) - stop) & (grams_n(b, n) - stop))

    # —— 该接的：话题确实接得上 —— #
    check("工程图学（4 字实体）", overlap("工程图学作业交了没", "我工程图学还差一张图") >= 1,
          str(overlap("工程图学作业交了没", "我工程图学还差一张图")))
    check("徐一珩（3 字人名）", overlap("徐一珩那个作业", "徐一珩说要改") >= 1,
          str(overlap("徐一珩那个作业", "徐一珩说要改")))
    check("羽毛球（3 字名词）", overlap("你羽毛球打得怎么样", "我羽毛球不太会") >= 1,
          str(overlap("你羽毛球打得怎么样", "我羽毛球不太会")))
    check("同一个群话题延续", overlap("明天几点集合", "那就明天下午两点集合吧") >= 1,
          str(overlap("明天几点集合", "那就明天下午两点集合吧")))

    # —— 不该接的：换了话题 —— #
    check("完全换话题（食堂 vs 四级）", overlap("今天食堂有红烧肉", "我明天要去考四级") == 0,
          str(overlap("今天食堂有红烧肉", "我明天要去考四级")))
    check("套话重合不触发（我觉得）", overlap("我觉得这个挺好", "我觉得不好") == 0,
          str(overlap("我觉得这个挺好", "我觉得不好")))
    check("套话重合不触发（是不是）", overlap("是不是这样啊", "是不是不太对") == 0,
          str(overlap("是不是这样啊", "是不是不太对")))

    # —— 代码结构断言 —— #
    check("handler 已注册", "async def group_ambient_talk" in src)
    check("会置真唤醒标志", "event.is_at_or_wake_command = True" in src)
    check("私聊直接返回", "if event.is_private_chat():" in src)
    check("已 @ 时不再处理",
          'if bool(getattr(event, "is_at_or_wake_command", False)):' in src)
    check("用 3 字窗口", "_AMBIENT_N = 3" in src)
    check("三处判定都走 _grams_n", src.count("self._grams_n(") >= 3,
          "实际 %d 处" % src.count("self._grams_n("))
    check("有三道成本闸",
          all(k in src for k in ("_AMBIENT_COOLDOWN", "_AMBIENT_PROB", "_AMBIENT_DAILY_CAP")))
    check("每日上限读配置", 'config.get("ambient_daily_cap"' in src)
    check("群白名单可配", 'config.get("ambient_groups"' in src)
    check("接话有埋点", "[ambient] 接话" in src)

    print()
    if FAIL:
        print("失败 %d 项：%s" % (len(FAIL), "、".join(FAIL)))
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
