# -*- coding: utf-8 -*-
"""_sticky_merge 行为测试：冷却期内复用、满 6 轮且低分才换、高置信立刻换。

不连模型、不读日志：直接构造 ToolRetriever 实例绕过 __init__，只测纯逻辑。
"""
import sys
from pathlib import Path

PLUGIN = Path(r"E:\Users\zjx\Desktop\deepseek接QQ小号\plugins\astrbot_plugin_shihai_behavior")
sys.path.insert(0, str(PLUGIN))
from modules import tool_retriever as tr  # noqa: E402

FAILED = 0


def check(name, got, want):
    global FAILED
    ok = got == want
    print(("  PASS " if ok else "  FAIL ") + name + ("" if ok else "  got=%r want=%r" % (got, want)))
    if not ok:
        FAILED += 1


def new_retriever():
    r = tr.ToolRetriever.__new__(tr.ToolRetriever)
    r._sticky = {}
    r._sticky_age = {}
    r._save_sticky = lambda: None
    return r


def main():
    print("场景 1：首轮无 prev → 直接落集合")
    r = new_retriever()
    a = ["send_message_to_user", "memory_remember", "qq_post_feed"]
    check("首轮返回 keep", r._sticky_merge("s1", a, ["qq_post_feed"], 0.30), a)
    check("落盘集合", r._sticky["s1"], a)

    print("场景 2：top-1 仍在 prev → 复用且冷却清零")
    r._sticky_age["s1"] = 4
    check("命中复用", r._sticky_merge("s1", ["other"], ["qq_post_feed"], 0.20), a)
    check("age 清零", r._sticky_age["s1"], 0)

    print("场景 3：top-1 不在 prev、低分 → 冷却内复用 6 轮，第 7 轮换")
    for i in range(tr.MIN_HOLD_ROUNDS):
        got = r._sticky_merge("s1", ["new_tool"], ["new_tool"], 0.30)
        check("第 %d 轮仍复用旧集" % (i + 1), got, a)
    got = r._sticky_merge("s1", ["new_tool"], ["new_tool"], 0.30)
    # 2026-11-20 改：换集不再整体重排，而是"旧成员顺序不动 + 新成员追加尾部"，
    # 这样工具块前缀的那一大段仍逐字相同、缓存继续命中。所以断言改成：
    # 旧集原样保留在前、新工具落在末尾。
    check("第 7 轮尾部追加", got[:len(a)], a)
    check("第 7 轮新工具在末尾", got[-1], "new_tool")
    check("切换后 age 归零", r._sticky_age["s1"], 0)

    print("场景 4：高置信（≥0.55）立刻换，不吃冷却")
    r2 = new_retriever()
    r2._sticky_merge("s2", a, ["qq_post_feed"], 0.30)
    got = r2._sticky_merge("s2", ["douyin_burst"], ["douyin_burst"], 0.62)
    # 同上：高置信时立刻把新工具追加进来（不再整体替换），旧成员顺序保留。
    check("0.62 立即追加", got[:len(a)], a)
    check("0.62 新工具在末尾", got[-1], "douyin_burst")

    print("场景 5：prev 长度超 STICKY_MAX 时不复用（防止集合膨胀）")
    r3 = new_retriever()
    big = ["t%d" % i for i in range(tr.STICKY_MAX + 2)]
    r3._sticky["s3"] = big
    got = r3._sticky_merge("s3", ["only"], ["only"], 0.10)
    check("超长集合并发切换", got, ["only"])

    print("\n结果：%s" % ("全部通过" if FAILED == 0 else "%d 项失败" % FAILED))
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
