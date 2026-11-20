# -*- coding: utf-8 -*-
"""验证记忆连贯性：群里刚聊完 → 私聊问"你记得吗"，她应该认得这件事。

只测"场景层"（哪个会话、聊的什么、多久以前），不测原话检索——
原话层按 origin 分桶，跨不过去是设计而不是缺陷。
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] /
                         "data/plugins/astrbot_plugin_shihai_behavior/modules"))

from selfstate import SessionStore, scene_recall_block

FAIL = []


def check(name, cond, detail=""):
    print(("OK   " if cond else "FAIL ") + name + (("  " + detail) if detail else ""))
    if not cond:
        FAIL.append(name)


def main():
    store = SessionStore("/tmp/_scene_test.json")
    store.items.clear()
    now = time.time()

    # 16:44 群聊
    store.touch("group:900000001", "group:900000001",
                "徐一珩工程图学作业交了没", 0.5, now - 5 * 60)
    # 16:47 另一个私聊（弟弟）
    store.touch("qq:10000003", "qq:10000003",
                "哥我明天考试", 0.2, now - 2 * 60)

    # 16:49 主人私聊，问"你还记得群里聊的吗"
    owner_key = "qq:10000001"
    scenes = store.recent_other(exclude_key=owner_key, hours=6)

    check("能看到别的会场的场景", len(scenes) >= 2, "%d 条" % len(scenes))
    check("按时间倒序（最近的在前）",
          all(scenes[i]["ago_min"] <= scenes[i + 1]["ago_min"]
              for i in range(len(scenes) - 1)),
          "｜".join(str(s["ago_min"]) for s in scenes))
    check("群聊场景在列表里", any(s["key"].startswith("group:") for s in scenes))
    check("topic 带上了关键词",
          any("工程图学" in s["topic"] for s in scenes))

    # 当前会话自己被排除
    self_scene = store.recent_other(exclude_key="group:900000001", hours=6)
    check("排除当前会话生效",
          all(s["key"] != "group:900000001" for s in self_scene))

    # 时间窗：10 小时前的场景不该进来
    old = store.recent_other(exclude_key=owner_key, hours=0.01)
    check("超时间窗的不返回", len(old) == 0, "%d 条" % len(old))

    blk = scene_recall_block(scenes)
    check("块非空", bool(blk))
    check("块里提到群里", "群里" in blk, blk[:60])
    check("块说的是经历不是检索",
          "检索" not in blk and "查到" not in blk)
    check("块不含原话引号堆叠", blk.count("「") == len(scenes),
          "「 出现 %d 次 / %d 条场景" % (blk.count("「"), len(scenes)))

    print()
    print(blk)
    print()
    if FAIL:
        print("失败 %d 项：%s" % (len(FAIL), "、".join(FAIL)))
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
