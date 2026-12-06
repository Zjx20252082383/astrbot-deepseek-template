# -*- coding: utf-8 -*-
"""广度/深度落地的回归测试（RA_BREADTH_V1，2026-11-21）。

对应论文 6.4.2 / 6.4.4 要给证据的三件事：
  A. 广度型（话题多、不交心）R 明显低于深度型（话题少、有自述）
  B. 什么都聊不上的寒暄停在 R_min，不会靠"每天打招呼"刷上去
  C. owner 的现有 R（0.8774）不被上限闸压坏——上限闸是给缺广度的对象用的

跑法: python tools\_test_relation_breadth.py
"""
import io
import json
import os
import sys
import tempfile
import time

PLUGIN = r"E:\Users\zjx\Desktop\deepseek接QQ小号\data\plugins\astrbot_plugin_shihai_behavior"
sys.path.insert(0, PLUGIN)
sys.path.insert(0, TEMP_HOLDER := tempfile.gettempdir())

from modules.relational import (  # noqa: E402
    RelationStore, topics_of, is_self_disclosure, breadth_depth,
    TOPIC_TAXONOMY, R_MIN, BREADTH_SOFT, step_once,
)

FAIL = []
PASS = [0]


def chk(name, cond, extra=""):
    if cond:
        PASS[0] += 1
        print("  PASS  %s %s" % (name, extra))
    else:
        FAIL.append(name)
        print("  FAIL  %s %s" % (name, extra))


STEP_H = 0.5
T0 = time.time() - 30 * STEP_H * 3600


def simulate(texts, tag):
    """30 次接触，每次间隔 0.5h，效价一律 +0.5（不看情绪，只看广度/深度差别）。"""
    path = os.path.join(tempfile.mkdtemp(), "rel.json")
    st = RelationStore(path)
    for i, txt in enumerate(texts):
        st.note(tag, 0.5, ts=T0 + i * STEP_H * 3600, text=txt)
    r = st.get(tag, now=T0 + (len(texts) - 1) * STEP_H * 3600)
    row = st.items[tag]
    b, d = breadth_depth(row.get("tp") or {}, int(row.get("np") or 0),
                         T0 + (len(texts) - 1) * STEP_H * 3600)
    return r, b, d, b * (0.4 + 0.6 * d), row


def main():
    print("== 1. 判据单测 ==")
    chk("可爱不算自述", not is_self_disclosure("哈哈，好可爱，我听你的"))
    chk("爱上算自述", is_self_disclosure("你会爱上我吗"))
    chk("转述不算自述", not is_self_disclosure("我妈说这电影好看"))
    chk("自身处境算自述", is_self_disclosure("我妈今天骂我"))
    chk("无第一人称不算", not is_self_disclosure("最近手头有点紧"))
    chk("八类词表齐", len(TOPIC_TAXONOMY) == 8, "实际 %d" % len(TOPIC_TAXONOMY))
    chk("考试归学业", topics_of("考研上岸") == {"学业"})
    chk("妈妈归家庭", "家庭" in topics_of("我妈今天骂我"))

    print("== 2. 三个 trace（广度型 / 深度型 / 寒暄） ==")
    breadth_texts = ["考试复习", "工作加班", "喜欢一个人", "家里妈妈", "医院体检",
                     "吃完饭了", "打游戏", "朋友聚会"] * 4   # 32 次，8 类，0 自述
    depth_texts = ["我怕考不上"] * 10 + ["我最近病了"] * 10 + ["我怕我妈不管我"] * 10
    cold_texts = ["你好", "在吗", "嗯嗯"] * 10

    r_b, b_b, d_b, rt_b, row_b = simulate(breadth_texts[:30], "x")
    r_d, b_d, d_d, rt_d, row_d = simulate(depth_texts, "x")
    r_c, b_c, d_c, rt_c, row_c = simulate(cold_texts, "x")

    print("  广度型 R=%.4f (b=%.3f d=%.3f rt=%.3f 类别=%d 自述=%d)"
          % (r_b, b_b, d_b, rt_b, len(row_b.get("tp") or {}), row_b.get("np") or 0))
    print("  深度型 R=%.4f (b=%.3f d=%.3f rt=%.3f 类别=%d 自述=%d)"
          % (r_d, b_d, d_d, rt_d, len(row_d.get("tp") or {}), row_d.get("np") or 0))
    print("  寒  暄 R=%.4f (b=%.3f d=%.3f rt=%.3f 类别=%d 自述=%d)"
          % (r_c, b_c, d_c, rt_c, len(row_c.get("tp") or {}), row_c.get("np") or 0))

    chk("深度型 > 广度型", r_d > r_b, "%.4f vs %.4f" % (r_d, r_b))
    chk("广度型 > 寒暄", r_b > r_c, "%.4f vs %.4f" % (r_b, r_c))
    chk("寒暄停在地板", abs(r_c - R_MIN) < 0.02, "%.4f" % r_c)
    chk("广度型被天花板压住(<0.5)", r_b < 0.5, "%.4f" % r_b)
    chk("深度型仍过 0.4", r_d > 0.4, "%.4f" % r_d)

    print("== 3. 上限闸本身 ==")
    plain = 0.9
    for _ in range(30):
        plain = step_once(plain, 1.0, 0.9, 0)
    capped = 0.9
    for _ in range(30):
        capped = step_once(capped, 1.0, 0.9, 0, r_target=0.2)
    chk("有闸值低于无闸值", capped < plain - 0.1,
        "capped=%.4f plain=%.4f" % (capped, plain))
    chk("闸不破下界", capped >= R_MIN - 1e-9, "%.4f" % capped)
    zero = 0.9
    for _ in range(30):
        zero = step_once(zero, 1.0, 0.9, 0, r_target=0.0)
    chk("零广度被压到地板附近", zero < R_MIN + BREADTH_SOFT + 1e-3, "%.4f" % zero)

    print("== 4. owner 回归：真实状态不被压坏 ==")
    real = r"E:\Users\zjx\Desktop\deepseek接QQ小号\data\plugin_data\astrbot_plugin_qq_toolbox\memory_v2\relation_state.json"
    tmp = os.path.join(tempfile.mkdtemp(), "rel.json")
    data = json.loads(io.open(real, encoding="utf-8").read())
    io.open(tmp, "w", encoding="utf-8").write(json.dumps(data, ensure_ascii=False))
    st = RelationStore(tmp)
    before = float((data.get("items") or {}).get("owner", {}).get("R") or 0)
    # 未回填行：_r_target 应返回 1.0（不设闸）
    chk("存量行未回填时不设闸", st._r_target(st.items["owner"], time.time()) == 1.0)
    # 回填后：owner 的 rt 应 ≈0.84，且不把 R 压下去
    st.items["owner"]["tp"] = {c: time.time() - 3600 for c in TOPIC_TAXONOMY}
    st.items["owner"]["np"] = 10
    st.items["owner"]["bf"] = 1
    rt = st._r_target(st.items["owner"], time.time())
    chk("owner 回填后 rt 落在 0.7~0.95", 0.7 <= rt <= 0.95, "rt=%.3f" % rt)
    r_after = st.get("owner", now=time.time())
    chk("owner R 不被压坏", r_after >= before - 0.02,
        "before=%.4f after=%.4f" % (before, r_after))

    print()
    print("通过 %d 项，失败 %d 项" % (PASS[0], len(FAIL)))
    if FAIL:
        for f in FAIL:
            print("  -", f)
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
