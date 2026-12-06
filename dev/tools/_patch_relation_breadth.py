# -*- coding: utf-8 -*-
"""把论文 6-5/6-6 的广度/深度落到 relational.py（RA_BREADTH_V1，2026-11-21）。

改什么：
  1) 常量与函数：TOPIC_TAXONOMY / PRIV_WORDS / topics_of / is_self_disclosure /
     breadth_depth（八类话题 + 私密自述，指数饱和）
  2) step_once 加 r_target 参数，**只当上限闸**（capped = r_target + 0.05）
  3) RelationStore._row 多存两个字段：tp（类别→最近命中时间）、np（自述条数）
  4) note() 收 text，据此累积 tp/np
  5) _advance 每步把 r_target 传进 step_once
  6) memory.py 的 note 调用把原话传进去

为什么是"上限闸"而不是替换 target：α=0.25、β=0.1238、γc=0.10，owner 现在
R=0.8774（c=1、ρσ≈0.84）。把 target 换成 R_target=0.84 的稳态是
(0.25·0.84+0.0186+0.10)/0.3738≈0.79，跨过 0.85 的「很熟」档位线——关系是慢
变量，不该有台阶。上限闸在 owner 上不生效（0.84+0.05>0.84），只在真正缺广度/
深度的对象上收紧，这正是 6-6「广度定天花板」要的效果。

跑法: python tools\_patch_relation_breadth.py
幂等：已打过（文件里有 RA_BREADTH_V1 标记）就跳过。
"""
import io
import os
import shutil
import sys
import time

BASE = r"E:\Users\zjx\Desktop\deepseek接QQ小号\data\plugins\astrbot_plugin_shihai_behavior"
REL = os.path.join(BASE, "modules", "relational.py")
MEM = os.path.join(BASE, "modules", "memory.py")
STAMP = time.strftime("%Y%m%d_%H%M%S")
MARK = "RA_BREADTH_V1"

FUNCS = '''# --------------------------------------------------------------------------
# 广度 / 深度（论文 6-5 / 6-6，2026-11-21 落地）
#
# 社会渗透理论把关系拆成"广度=涉及多少话题类别"与"深度=深入到什么程度"。
# 这两个维度在这里都有可观测对应物：话题类别数、自述私密事实条数，都是
# 从原话里数出来的，不引入不可观测的心理量。本模块只借这一对结构，不主张
# 系统拥有关系或信任（与论文 2.5.7 的边界声明一致）。
# --------------------------------------------------------------------------
TOPIC_TAXONOMY: Dict[str, tuple] = {
    "学业": ("考试", "考研", "复习", "作业", "论文", "答辩", "上课", "成绩", "学校",
             "老师", "毕设", "挂科", "绩点", "课程", "自习"),
    "工作": ("工作", "上班", "加班", "实习", "项目", "老板", "同事", "工资", "面试",
             "简历", "开会", "代码", "需求", "deadline", "请假", "出差"),
    "情感": ("喜欢", "爱上", "心动", "表白", "分手", "恋爱", "想你", "吃醋",
             "暗恋", "心疼", "舍不得"),
    "家庭": ("妈", "爸", "姐", "哥", "弟", "妹", "奶奶", "爷爷", "家里", "回家",
             "亲戚", "姑姑", "舅舅", "老家"),
    "健康": ("病", "疼", "医院", "药", "失眠", "头疼", "感冒", "体检", "减肥",
             "发烧", "熬夜", "睡"),
    "日常": ("吃", "饭", "外卖", "奶茶", "洗澡", "起床", "天气", "下雨", "出门",
             "宿舍", "地铁", "快递", "超市", "打车"),
    "兴趣": ("游戏", "电影", "音乐", "歌", "抖音", "视频", "小说", "篮球", "足球",
             "跑步", "画画", "动漫", "追剧", "摄影", "旅行"),
    "社交": ("朋友", "同学", "聚会", "生日", "礼物", "室友", "社团", "面基"),
}
# 私密自述词（第一人称 + 命中此表才算一条 depth）
PRIV_WORDS: tuple = ("钱", "工资", "穷", "借钱", "病", "疼", "医院", "失眠", "哭",
                     "怕", "难受", "焦虑", "抑郁", "分手", "喜欢", "爱上", "恋爱",
                     "秘密", "丢人", "自卑", "压力", "房租", "贷款", "吵架",
                     "孤独", "委屈", "后悔", "想家")
FIRST_PERSON: tuple = ("我", "俺", "咱", "自己")
_FAMILY: tuple = ("妈", "爸", "姐", "哥", "弟", "妹", "奶奶", "爷爷", "姑姑", "舅舅")
_SAYVERB: tuple = ("说", "讲", "觉得", "告诉", "嫌", "让", "叫", "问", "夸")
# 子串误判剔除：实测"哈哈，好可爱，我听你的"被判成自述——单字"爱"命中了"可爱"
FALSE_FRIENDS: tuple = ("可爱", "爱心", "爱好")

BREADTH_TAU = 3.0        # |T_p| 饱和常数（论文 6-5：聊过三类落在 0.63）
DEPTH_TAU = 5.0          # n_priv 饱和常数
TOPIC_HALFLIFE_H = 168.0  # 话题活跃度半衰期 7 天（不设硬阈值，避免阶梯式跳变）
BREADTH_SOFT = 0.05      # 上限闸的边界余量（工程取值，非标定结果）


def topics_of(text: str) -> set:
    """把一句话归并到八个话题类别（子串匹配，归不进去的丢弃）。"""
    out = set()
    t = str(text or "")
    for cls, words in TOPIC_TAXONOMY.items():
        for w in words:
            if w in t:
                out.add(cls)
                break
    return out


def is_self_disclosure(text: str) -> bool:
    """第一人称 + 私密词 = 一条自述；家人称谓后的转述不算（论文 6.4.5）。"""
    t = str(text or "")
    for bad in FALSE_FRIENDS:
        t = t.replace(bad, "　")
    if not any(p in t for p in FIRST_PERSON):
        return False
    if not any(w in t for w in PRIV_WORDS):
        return False
    for fam in _FAMILY:
        i = t.find(fam)
        while i >= 0:
            tail = t[i + len(fam): i + len(fam) + 14]
            for verb in _SAYVERB:
                j = tail.find(verb)
                if j >= 0 and not any(p in tail[j + len(verb):] for p in FIRST_PERSON):
                    return False
            i = t.find(fam, i + 1)
    return True


def breadth_depth(topics: Dict[str, float], n_priv: int, now: float) -> tuple:
    """广度按 7 天半衰加权计数（只增不减会让一年不联系的人仍 0.98）。"""
    w_sum = 0.0
    for _cls, ts in (topics or {}).items():
        try:
            dh = max(0.0, (float(now) - float(ts)) / 3600.0)
        except (TypeError, ValueError):
            continue
        w_sum += 0.5 ** (dh / TOPIC_HALFLIFE_H)
    b = 1.0 - math.exp(-w_sum / BREADTH_TAU)
    d = 1.0 - math.exp(-max(0, int(n_priv or 0)) / DEPTH_TAU)
    return b, d


'''

# ---- 1) 常量与函数插在 sigmoid 之前 ----
ANCHOR1 = "def sigmoid(x: float) -> float:"

# ---- 2) step_once 签名 ----
OLD2 = ("def step_once(r: float, rho_v: float, valence: float, commitment: int,\n"
        "              dt: float = DT_HOURS, alpha: Optional[float] = None) -> float:")
NEW2 = ("def step_once(r: float, rho_v: float, valence: float, commitment: int,\n"
        "              dt: float = DT_HOURS, alpha: Optional[float] = None,\n"
        "              r_target: Optional[float] = None) -> float:")

# ---- 3) step_once 内部：上限闸 ----
OLD3 = """    a = ALPHA if alpha is None else float(alpha)
    r = project(r)
    target = rho_v * sigmoid(KAPPA * float(valence))
    f = a * (target - r) - BETA * (r - R_MIN) + GAMMA * (1.0 if commitment else 0.0)"""
NEW3 = """    a = ALPHA if alpha is None else float(alpha)
    r = project(r)
    target = rho_v * sigmoid(KAPPA * float(valence))
    if r_target is not None:
        # 广度/深度给出的关系目标只作上限闸（RA_BREADTH_V1）：命中了广度才谈得上
        # 关系，广度越窄天花板越低；余量避免在 0.60/0.85 档位线上抖动。
        cap = min(1.0, max(0.0, float(r_target)) + BREADTH_SOFT)
        if target > cap:
            target = cap
    f = a * (target - r) - BETA * (r - R_MIN) + GAMMA * (1.0 if commitment else 0.0)"""

# ---- 4) _row 默认多两个字段 ----
OLD4 = """                "notes": 0,          # 累计互动条数（审计用）
            }"""
NEW4 = """                "notes": 0,          # 累计互动条数（审计用）
                "tp": {},            # 话题类别 → 最近命中时间（RA_BREADTH_V1）
                "np": 0,             # 自述私密事实条数
            }"""

# ---- 5) note 签名 ----
OLD5 = ('    def note(self, obj: str, valence: float, ts: Optional[float] = None) -> float:\n'
        '        """记一次互动：入 24h 窗，顺便把状态积分到此刻。"""')
NEW5 = ('    def note(self, obj: str, valence: float, ts: Optional[float] = None,\n'
        '             text: str = "") -> float:\n'
        '        """记一次互动：入 24h 窗 + 广度深度累积，顺便把状态积分到此刻。"""')

# ---- 6) note 内部：累积 tp / np ----
OLD6 = '        row["notes"] = int(row.get("notes") or 0) + 1'
NEW6 = '''        row["notes"] = int(row.get("notes") or 0) + 1
        # 广度/深度（RA_BREADTH_V1）：原话里数话题类别与私密自述，不调模型——
        # 关系边要在 tick 里同步推进，等不起一次推理。
        try:
            txt = str(text or "")
            if txt:
                tp = row.get("tp")
                if not isinstance(tp, dict):
                    tp = {}
                    row["tp"] = tp
                for cls in topics_of(txt):
                    prev = float(tp.get(cls) or 0.0)
                    if ts > prev:
                        tp[cls] = float(ts)
                if is_self_disclosure(txt):
                    row["np"] = int(row.get("np") or 0) + 1
        except Exception:  # noqa: BLE001 - 数不出来不能挡住关系推进
            pass'''

# ---- 7) _advance 每步传 r_target ----
OLD7 = '            r = step_once(r, rho(n), v, c, alpha=ALPHA * self.alpha_scale)'
NEW7 = ('            r = step_once(r, rho(n), v, c, alpha=ALPHA * self.alpha_scale,\n'
        '                          r_target=self._r_target(row, t))')

# ---- 8) _r_target 方法插在 _advance 之前 ----
ANCHOR8 = '    def _advance(self, obj: str, now: Optional[float] = None) -> float:'
NEW8 = '''    def _r_target(self, row: Dict[str, Any], now: float) -> float:
        """该对象的关系目标下限闸值（论文 6-5 / 6-6，RA_BREADTH_V1）。"""
        tp = row.get("tp")
        if not isinstance(tp, dict):
            tp = {}
        b, d = breadth_depth(tp, int(row.get("np") or 0), now)
        return b * (0.4 + 0.6 * d)

''' + ANCHOR8

# ---- 9) memory.py 传原话 ----
OLD9 = '            self._rel.note(tag, v, now)'
NEW9 = '            self._rel.note(tag, v, now, text=text)  # RA_BREADTH_V1'


def patch(path, pairs, insert_before=None):
    raw = io.open(path, encoding="utf-8-sig").read()
    if MARK in raw:
        print("  已打过标记，跳过:", os.path.basename(path))
        return 0
    bak = "%s_bak_rabreadth_%s" % (path, STAMP)
    shutil.copy2(path, bak)
    out = raw
    done = 0
    for old, new in pairs:
        if old not in out:
            print("  [跳过] 锚点未命中:", old.splitlines()[0][:70])
            continue
        out = out.replace(old, new, 1)
        done += 1
    if insert_before:
        old, new = insert_before
        if old in out:
            out = out.replace(old, new, 1)
            done += 1
        else:
            print("  [跳过] 插入锚点未命中:", old.splitlines()[0][:70])
    io.open(path, "w", encoding="utf-8").write(out)
    print("  写回 %s（%d 处），备份 %s" % (os.path.basename(path), done,
                                       os.path.basename(bak)))
    return done


def main():
    print("== relational.py ==")
    n1 = patch(REL, [(OLD2, NEW2), (OLD3, NEW3), (OLD4, NEW4),
                     (OLD5, NEW5), (OLD6, NEW6), (OLD7, NEW7)],
               insert_before=(ANCHOR8, NEW8))
    print("== 常量块 ==")
    raw = io.open(REL, encoding="utf-8").read()
    head = raw.split("def sigmoid", 1)[0] if "def sigmoid" in raw else raw
    if "TOPIC_TAXONOMY" not in head:
        # 常量块单独插一次，锚在 sigmoid
        if ANCHOR1 in raw:
            raw2 = raw.replace(ANCHOR1, FUNCS + ANCHOR1, 1)
            io.open(REL, "w", encoding="utf-8").write(raw2)
            print("  常量块已插入")
        else:
            print("  [失败] 找不到 def sigmoid 锚点")
            return 1
    else:
        print("  常量块已存在，跳过")
    print("== memory.py ==")
    n2 = patch(MEM, [(OLD9, NEW9)])
    print("完成：relational %d 处，memory %d 处" % (n1, n2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
