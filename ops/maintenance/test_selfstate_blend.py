# -*- coding: utf-8 -*-
"""验证跨会话情绪底色：群里高兴 → 私聊第一句不应该"情绪很平"。

这是"行为一致性"的最小可验证单元：不连真实 QQ、不烧 token，
只喂两条刺激，看两个不同会话读到的情绪是否共享同一条基线。
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] /
                         "data/plugins/astrbot_plugin_shihai_behavior/modules"))

from selfstate import (SessionStore, GLOBAL_KEY, BLEND_GLOBAL,
                       session_block, _top_dim)

FAIL = []


def check(name, cond, detail=""):
    print(("OK   " if cond else "FAIL ") + name + (("  " + detail) if detail else ""))
    if not cond:
        FAIL.append(name)


def main():
    store = SessionStore("/tmp/_selfstate_test.json")
    store.items.clear()

    # 场景：16:44 在群里聊得很热闹（连续 3 条正向刺激）
    now = time.time()
    for i in range(3):
        store.touch("group:900000001", "group:900000001",
                    "你好呀今天真开心", 0.8, now - (10 - i * 3))

    # 16:49 私聊第一条：还什么都没说
    priv = "qq:10000001"
    row_priv = store.effective(priv, now)
    check("私聊能拿到状态（不是 None）", row_priv is not None)

    g = store.items.get(GLOBAL_KEY)
    check("全局底色被写入", g is not None and g["turns"] >= 3,
          "turns=%s" % (g["turns"] if g else "-"))
    check("全局 happy 已上升", g and g["e"]["happy"] > 0.3,
          "happy=%.3f" % (g["e"]["happy"] if g else 0))

    # 核心断言：私聊分片从未被 touch 过，但读出来应该带着群里的情绪
    dim_priv, s_priv = _top_dim(row_priv)
    check("私聊读到的底色不是'很平'", s_priv >= 0.12,
          "top=%s strength=%.3f" % (dim_priv, s_priv))

    group_row = store.effective("group:900000001", now)
    dim_grp, s_grp = _top_dim(group_row)
    check("两个会话读到的主情绪方向一致", dim_priv == dim_grp,
          "priv=%s group=%s" % (dim_priv, dim_grp))
    check("但强度仍有差异（没有完全串场）", abs(s_grp - s_priv) > 1e-6,
          "group=%.3f priv=%.3f" % (s_grp, s_priv))

    # 新分片继承全局：第一次跟陌生人说话时不该从 0 起
    fresh = "qq:10000004"
    store.touch(fresh, fresh, "在吗", 0.0, now)
    fresh_e = store.items[fresh]["e"]["happy"]
    check("新分片继承全局底色（不从 0 起算）", fresh_e > 0.2,
          "happy=%.3f" % fresh_e)

    # 负向刺激也要进全局
    store.touch("qq:10000003", "qq:10000003", "烦死了真讨厌", -0.9, now)
    g2 = store.items[GLOBAL_KEY]
    check("负向刺激进全局 sad", g2["e"]["sad"] > 0.05,
          "sad=%.3f" % g2["e"]["sad"])

    # rollover 不能把全局底色归档掉
    out = store.rollover(now + 3 * 3600)
    check("rollover 保留了全局键", GLOBAL_KEY in store.items)
    check("rollover 归档了空闲分片", len(out) >= 1, "归档 %d 条" % len(out))

    # 提示词块本体：不含主人的任何内容
    blk = session_block(row_priv, 0.35)
    check("状态块不含主人字样", "鑫鑫" not in blk and "owner" not in blk)
    check("状态块有内容", "此刻的状态" in blk, blk[:40])

    print()
    if FAIL:
        print("失败 %d 项：%s" % (len(FAIL), "、".join(FAIL)))
        return 1
    print("全部通过（%d 项）" % 9)
    return 0


if __name__ == "__main__":
    sys.exit(main())
