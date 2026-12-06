# -*- coding: utf-8 -*-
"""粘滞"尾部追加"单测。

背景：换话题时旧实现整体换集，工具块从头重排 → 后面几十 k 历史全价重算。
新实现只把新成员追加到末尾，prev 的顺序一个不动，前缀继续命中。
"""
import sys
sys.path.insert(0, r"E:\Users\zjx\Desktop\deepseek接QQ小号\plugins")

from astrbot_plugin_shihai_behavior.modules import tool_retriever as tr


def mk():
    r = tr.ToolRetriever.__new__(tr.ToolRetriever)
    r._sticky = {}
    r._sticky_age = {}
    r._last_query = {}
    r._index = {}
    return r


r = mk()
sid = "s1"

# 场景1：冷却期内、top-1 未覆盖 → 继续沿用旧集（一个字都不动）
r._sticky[sid] = ["A", "B", "C"]
r._sticky_age[sid] = 0
out = r._sticky_merge(sid, ["D", "E"], ["D"], top_score=0.20)
assert out == ["A", "B", "C"], out
print("场景1 冷却沿用 ->", out)

# 场景2：冷却期满 → 尾部追加，前面的 A,B,C 顺序不变
r._sticky_age[sid] = tr.MIN_HOLD_ROUNDS
out = r._sticky_merge(sid, ["D", "A", "B"], ["D"], top_score=0.20)
assert out[:3] == ["A", "B", "C"], out
assert out == ["A", "B", "C", "D"], out
print("场景2 尾部追加 ->", out)

# 场景3：追加后超上限 → 整体换
r._sticky[sid] = ["T%d" % i for i in range(tr.STICKY_MAX)]
r._sticky_age[sid] = tr.MIN_HOLD_ROUNDS
out = r._sticky_merge(sid, ["X", "Y", "Z"], ["X"], top_score=0.20)
assert out == ["X", "Y", "Z"], out
print("场景3 到上限整体换 ->", out, "（长度 %d）" % len(out))

# 场景4：新 keep 全在 prev 里 → 不追加，原样（top-1 覆盖走的是更早那条分支）
r._sticky[sid] = ["A", "B", "C"]
r._sticky_age[sid] = tr.MIN_HOLD_ROUNDS
out = r._sticky_merge(sid, ["C", "A"], ["C"], top_score=0.20)
assert out == ["A", "B", "C"], out
print("场景4 无新成员 ->", out)

# 场景5：追加数量受 STICKY_APPEND 限制（一次最多加 2 个）
r._sticky[sid] = ["A", "B"]
r._sticky_age[sid] = tr.MIN_HOLD_ROUNDS
out = r._sticky_merge(sid, ["C", "D", "E", "F"], ["C"], top_score=0.20)
assert out == ["A", "B", "C", "D"], out
print("场景5 限量追加 ->", out)

print("\n全部通过（STICKY_MAX=%d, STICKY_APPEND=%d, MIN_HOLD_ROUNDS=%d）"
      % (tr.STICKY_MAX, tr.STICKY_APPEND, tr.MIN_HOLD_ROUNDS))
