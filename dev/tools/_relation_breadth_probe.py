# -*- coding: utf-8 -*-
"""只读探针：按论文 6-5/6-6 口径，用现有逐字归档算广度/深度落点。

2026-11-21 新增。目的与 11-15 的教训一致：先把 1465 条真实原话跑一遍字段分布，
确认 breadth/depth 不塌（r_target 长期贴 R_min 就等于没实现），再决定参数。
只读 transcript.db，不写任何线上数据。

用法: python tools\_relation_breadth_probe.py
"""
import math
import os
import sqlite3
import sys
import time

DB = r"E:\Users\zjx\Desktop\deepseek接QQ小号\data\plugin_data\astrbot_plugin_qq_toolbox\memory_v2\transcript.db"
OWNER = "10000001"

# 八类话题词表（论文 6.4.5 明说这是人工划定、未标定；此处口径与正文一致）
TOPIC_TAXONOMY = {
    "学业": ("考试", "考研", "复习", "作业", "论文", "答辩", "上课", "成绩", "学校",
             "老师", "毕设", "挂科", "绩点", "课程", "自习", "题"),
    "工作": ("工作", "上班", "加班", "实习", "项目", "老板", "同事", "工资", "面试",
             "简历", "开会", "代码", "需求", "deadline", "请假", "出差"),
    "情感": ("喜欢", "爱", "心动", "表白", "分手", "恋爱", "想你", "吵架", "吃醋",
             "暗恋", "难过", "心疼", "舍不得"),
    "家庭": ("妈", "爸", "姐", "哥", "弟", "妹", "奶奶", "爷爷", "家里", "回家",
             "亲戚", "姑姑", "舅舅", "爸妈", "老家"),
    "健康": ("病", "疼", "医院", "药", "失眠", "头疼", "感冒", "体检", "累",
             "减肥", "发烧", "熬夜", "睡"),
    "日常": ("吃", "饭", "外卖", "奶茶", "洗澡", "起床", "天气", "下雨", "出门",
             "宿舍", "地铁", "快递", "超市", "打车"),
    "兴趣": ("游戏", "电影", "音乐", "歌", "抖音", "视频", "小说", "篮球", "足球",
             "跑步", "画", "动漫", "追剧", "番", "摄影", "旅行"),
    "社交": ("朋友", "同学", "群", "聚会", "约", "生日", "礼物", "室友", "社团",
             "认识", "面基"),
}

# 私密自述词（论文 6.4.5：第一人称 + 私密词，人工词表，未标定）
PRIV_WORDS = ("钱", "工资", "穷", "借钱", "病", "疼", "医院", "失眠", "哭", "怕",
              "难受", "焦虑", "抑郁", "分手", "喜欢", "爱上", "恋爱", "秘密", "丢人",
              "自卑", "压力", "房租", "贷款", "吵架", "孤独", "委屈", "后悔", "想家")
# 子串误判剔除：2026-11-21 实测"哈哈，好可爱，我听你的"被判成自述——
# 单字"爱"命中了"可爱"。改成二元词后再把这几处组合词先抹掉。
FALSE_FRIENDS = ("可爱", "爱心", "爱好", "爱人节")

FIRST_PERSON = ("我", "俺", "咱", "自己")
# 转述排除：家人称谓 + 转述动词，且动词之后不再出现第一人称
FAMILY = ("妈", "爸", "姐", "哥", "弟", "妹", "奶奶", "爷爷", "姑姑", "舅舅")
SAYVERB = ("说", "讲", "觉得", "告诉", "嫌", "让", "叫", "问", "夸")

BREADTH_TAU = 3.0
DEPTH_TAU = 5.0
TOPIC_HALFLIFE_H = 168.0   # 7 天


def topics_of(text: str) -> set:
    out = set()
    for cls, words in TOPIC_TAXONOMY.items():
        for w in words:
            if w in text:
                out.add(cls)
                break
    return out


def is_self_disclosure(text: str) -> bool:
    for bad in FALSE_FRIENDS:
        text = text.replace(bad, "　")
    if not any(p in text for p in FIRST_PERSON):
        return False
    if not any(w in text for w in PRIV_WORDS):
        return False
    # 转述排除：家人称谓后紧跟转述动词，且动词之后没有第一人称
    for fam in FAMILY:
        i = text.find(fam)
        while i >= 0:
            tail = text[i + len(fam): i + len(fam) + 14]
            for verb in SAYVERB:
                j = tail.find(verb)
                if j >= 0:
                    after = tail[j + len(verb):]
                    if not any(p in after for p in FIRST_PERSON):
                        return False
            i = text.find(fam, i + 1)
    return True


def main():
    if not os.path.exists(DB):
        print("库不存在:", DB)
        return 2
    conn = sqlite3.connect(DB)
    cur = conn.cursor()
    rows = cur.execute(
        "SELECT ts, content FROM transcript WHERE sender_id=? AND role='user' "
        "AND kind='text' ORDER BY ts", (OWNER,)).fetchall()
    if not rows:
        print("没查到 owner 的文本消息")
        return 1
    now = time.time()
    t_first = time.strftime("%Y-%m-%d %H:%M", time.localtime(rows[0][0]))

    cls_last = {}          # 类别 -> 最近一次出现的时间
    cls_hits = {}          # 类别 -> 命中次数（裸计数，对照用）
    n_priv = 0
    priv_samples = []
    for ts, content in rows:
        text = str(content or "")
        for cls in topics_of(text):
            cls_last[cls] = max(cls_last.get(cls, 0.0), float(ts))
            cls_hits[cls] = cls_hits.get(cls, 0) + 1
        if is_self_disclosure(text):
            n_priv += 1
            if len(priv_samples) < 5:
                priv_samples.append(text[:40])

    weight_sum = 0.0
    for cls, ts_last in cls_last.items():
        dh = max(0.0, (now - ts_last) / 3600.0)
        weight_sum += 0.5 ** (dh / TOPIC_HALFLIFE_H)

    breadth = 1 - math.exp(-weight_sum / BREADTH_TAU)
    depth = 1 - math.exp(-n_priv / DEPTH_TAU)
    r_target = breadth * (0.4 + 0.6 * depth)

    print("owner 文本消息 %d 条，自 %s 起" % (len(rows), t_first))
    print("类别命中（裸计数）:", ", ".join(
        "%s=%d" % (k, v) for k, v in sorted(cls_hits.items(), key=lambda x: -x[1])))
    print("类别数(裸) %d / 加权 |T_p| %.2f" % (len(cls_last), weight_sum))
    print("最近一次各类:", ", ".join(
        "%s@%s" % (k, time.strftime("%m-%d", time.localtime(t))) for k, t in cls_last.items()))
    print("n_priv=%d" % n_priv)
    print("breadth=%.3f  depth=%.3f  R_target=%.3f" % (breadth, depth, r_target))
    print("对照：裸计数 breadth=%.3f（若不做半衰加权，广度只增不减）" %
          (1 - math.exp(-len(cls_last) / BREADTH_TAU)))
    if priv_samples:
        print("自述样例（前 %d 条，仅本地打印）:" % len(priv_samples))
        for s in priv_samples:
            print("  -", s)
    conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
