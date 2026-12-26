#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""关系层话题归并 / 自述判据的回归脚本（零第三方依赖，只用标准库）。

验的是会部署的那份代码：直接加载 plugins/astrbot_plugin_shihai/mind/relationship.py。

    python sim/test_relationship_topics.py

四组：
    A 话题映射：词 → 类别，归不进去的丢弃
    B 广度：日常闲聊不该把 breadth 顶满；多类话题才该高
    C 自述判据：转述家人的话不算自述，讲自己的处境仍算
    D 话题活跃度：7 天半衰期，长期不聊要掉下来
"""
from __future__ import annotations

import importlib.util
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REL = ROOT / "plugins" / "astrbot_plugin_shihai" / "mind" / "relationship.py"

_spec = importlib.util.spec_from_file_location("shihai_relationship", REL)
relm = importlib.util.module_from_spec(_spec)
sys.modules["shihai_relationship"] = relm          # dataclass 要回查模块
_spec.loader.exec_module(relm)

ok = fail = 0


def check(name, cond, extra=""):
    global ok, fail
    if cond:
        ok += 1
        print("  [OK] %s %s" % (name, extra))
    else:
        fail += 1
        print("  [XX] %s %s" % (name, extra))
    return cond


# ---------------- A. 话题映射 ----------------
print("A 话题映射")
CASES = [
    ("天气", "日常"), ("食堂", "日常"), ("排队", "日常"), ("快递", "日常"),
    ("考研", "学业"), ("论文", "学业"), ("导师", "学业"), ("作业", "学业"),
    ("考试", "学业"), ("保研", "学业"), ("毕设", "学业"),
    ("失恋", "情感"), ("分手", "情感"), ("表白", "情感"),
    ("失眠", "健康"), ("焦虑", "健康"), ("医院", "健康"), ("体检", "健康"),
    ("妈", "家庭"), ("爸", "家庭"), ("弟弟", "家庭"), ("老家", "家庭"),
    ("加班", "工作"), ("辞职", "工作"), ("面试", "工作"), ("实习", "工作"),
    ("游戏", "兴趣"), ("电影", "兴趣"), ("音乐", "兴趣"), ("球赛", "兴趣"),
    ("室友", "社交"), ("社团", "社交"), ("聚餐", "社交"),
]
for kw, want in CASES:
    check("%s -> %s" % (kw, want), relm.normalize_topic(kw) == want,
          "实测 " + repr(relm.normalize_topic(kw)))
check("无关词被丢弃", relm.normalize_topic("嗯嗯") == "", repr(relm.normalize_topic("嗯嗯")))
check("复合词「考研上岸」-> 学业", relm.normalize_topic("考研上岸") == "学业")
check("复合词「毕业论文」-> 学业", relm.normalize_topic("毕业论文") == "学业")
check("「大家」不算家庭", relm.normalize_topic("大家") == "", repr(relm.normalize_topic("大家")))


# ---------------- B. 广度 ----------------
print("\nB 广度")
def feed(edge, words, now=1000.0):
    for w in words:
        edge.contact([w], 0, now, 0.7)
    return edge


# 只聊一类：一个人连着说十条家常，广度应该很低
daily = ["天气", "食堂", "吃饭", "外卖", "睡觉", "快递", "宿舍", "公交", "排队", "下雨"]
e_daily = feed(relm.RelationEdge("daily"), daily)
check("十条纯日常 -> 1 类", len(e_daily.topics) == 1, str(sorted(e_daily.topics)))
check("纯日常 breadth < 0.35", e_daily.breadth() < 0.35, "%.3f" % e_daily.breadth())

# 八个类别全覆盖
wide = ["考研", "加班", "失恋", "我妈骂我", "失眠", "食堂", "打游戏", "室友聚餐"]
e_wide = feed(relm.RelationEdge("wide"), wide)
check("八类全覆盖 -> 8 类", len(e_wide.topics) == 8, str(sorted(e_wide.topics)))
check("八类 breadth > 0.85", e_wide.breadth() > 0.85, "%.3f" % e_wide.breadth())

# 尺度校准：三类正好落在 1-exp(-1)
e3 = feed(relm.RelationEdge("three"), ["考研", "加班", "失恋"])
check("三类 breadth ≈ 0.632", abs(e3.breadth() - (1 - math.exp(-1))) < 1e-6,
      "%.4f" % e3.breadth())

# 广度不再随消息条数无限上涨
for i in range(60):
    e_daily.contact(["食堂"], 0, 1000.0 + i * 60, 0.7)
check("连聊 60 条同一类，breadth 不变", abs(e_daily.breadth() - (1 - math.exp(-1 / 3.0))) < 1e-6,
      "%.4f" % e_daily.breadth())


# ---------------- C. 自述判据 ----------------
print("\nC 自述判据")
NS = [
    ("我妈说这电影好看", False, "转述"),
    ("我妈跟我说她生病了", False, "转述"),
    ("我爸觉得我不该辞职", True, "转述的是看法，但透露的是我自己的处境"),
    ("我妈今天骂我，我很委屈", True, "施压，是自述"),
    ("我和我爸吵架了", True, "冲突，是自述"),
    ("我爸让我帮他修电脑", True, "委托，是自述"),
    ("我爸不让我考研", True, "施压，是自述"),
    ("我妈说我失恋了要去看心理医生", True, "说之后仍有「我」"),
    ("我最近胃疼睡不着我妈也不管", True, "无转述动词"),
    ("我最近很焦虑", True, "直接自述"),
    ("最近天气不错", False, "无第一人称"),
]
for txt, want, why in NS:
    got = relm._is_self_disclosure(txt)
    check("%s → %s（%s）" % (txt[:20], "自述" if want else "不是", why), got == want,
          "实测 " + str(got))


# ---------------- D. 话题活跃度 ----------------
print("\nD 话题活跃度")
e_dec = feed(relm.RelationEdge("decay"),
             ["考研", "加班", "失恋", "我妈骂我", "失眠", "食堂", "游戏", "室友"])
b0 = e_dec.breadth(1000.0)
b7 = e_dec.breadth(1000.0 + 168 * 3600)
b30 = e_dec.breadth(1000.0 + 30 * 24 * 3600)
print("  8 类：刚聊完 %.3f / 7 天后 %.3f / 30 天后 %.3f" % (b0, b7, b30))
check("刚聊完 > 7 天后", b0 > b7)
check("7 天后 ≈ 半数权重（n=4）", abs(b7 - (1 - math.exp(-4 / 3.0))) < 0.05, "%.3f" % b7)
check("30 天后大幅回落", b30 < 0.15, "%.3f" % b30)
check("不传 now 时退回历史累计（向后兼容）", abs(e_dec.breadth() - b0) < 1e-9)


# ---------------- E. 旧状态文件迁移 ----------------
print("\nE 旧状态文件迁移")
old_edge = relm.RelationEdge.from_dict({
    "person": "owner",
    "topics": ["天气", "食堂", "电影", "作业", "考研", "嗯嗯"],
    "private_n": 3,
})
check("旧词被归并成类别", old_edge.topics == {"日常", "兴趣", "学业"}, str(sorted(old_edge.topics)))
check("归不进去的词被丢弃", "嗯嗯" not in old_edge.topics)
check("迁移后 breadth 不再是满的", old_edge.breadth() < 0.65, "%.3f" % old_edge.breadth())
new_edge = relm.RelationEdge.from_dict({
    "person": "owner", "topics": ["日常", "学业"], "topic_last": {"日常": 1000.0},
})
check("已是类别名的原样保留", new_edge.topics == {"日常", "学业"}, str(sorted(new_edge.topics)))
check("topic_last 迁移", new_edge.topic_last.get("日常") == 1000.0, str(new_edge.topic_last))


# ---------------- 输出 ----------------
print("\n结果：%d 通过 / %d 失败" % (ok, fail))
sys.exit(1 if fail else 0)
