# -*- coding: utf-8 -*-
"""抖音授权闸门单测：该过的要过，不能过的绝不能过。

判定放宽的收益：一次调用就能发，省掉「先准备→她说发→再发」的往返。
风险点：11-15 那次误发（"你能发抖音吗"被当成授权）不能复现。
"""
import sys
sys.path.insert(0, r"E:\Users\zjx\Desktop\deepseek接QQ小号\plugins")

from astrbot_plugin_shihai_behavior.draw import _is_go_ahead

SHOULD_PASS = [
    "发",
    "发吧",
    "发出去",
    "可以发",
    "帮我发",
    "帮我把这张图发抖音",
    "那就发抖音吧",
    "发这条",
    "直接发",
    "现在就发",
    "把刚才那条发出去",
    "好，你发吧",
    "发个抖音视频",
]
MUST_BLOCK = [
    "你能发抖音吗",
    "能不能发抖音",
    "怎么发抖音",
    "你今天发了几条了",
    "我看到了你发的抖音",
    "你上次发的抖音不错",
    "我不想发抖音",
    "别发了",
    "算了不发",
    "先别发",
    "抖音怎么上传",
    "你发过抖音没",
]

fail = 0
for t in SHOULD_PASS:
    if not _is_go_ahead(t):
        print("[漏] 应放行却拒了：", t)
        fail += 1
for t in MUST_BLOCK:
    if _is_go_ahead(t):
        print("[误] 应拒绝却放行：", t)
        fail += 1

print("\n放行 %d 例、拦截 %d 例，失败 %d" % (len(SHOULD_PASS), len(MUST_BLOCK), fail))
raise SystemExit(1 if fail else 0)
