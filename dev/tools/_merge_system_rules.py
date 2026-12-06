# -*- coding: utf-8 -*-
"""把 main.py 里五条零散规则合并成两块：输出形式 + 材料认知。

合并依据（鑫鑫 2026-11-20 的要求）：每条约束标上踩坑案例编号、注释写明合并原因和日期、
合并后跑踩坑场景测试（test_prompt_rules.py）。

五条原规则与编号：
  P-1113-A 这一轮只说一句（对方连发短答时压缩输出）
  P-1113-B 一次只说一件事（最多三件、说完就停）
  P-1113-C 别缝记忆（不同人/不同场合的事不能拼成一件）
  P-1115   只用自己的口吻（不许写「用户：…」替人配台词）
  P-1119   看不懂就问（不许拿 OCR 的字当"我懂了"再编解释）

合并后：
  块 1【话怎么说】= P-1113-B + P-1115（都在管"话怎么出口"）
  块 2【材料怎么用】= P-1113-C + P-1119（都在管"信息不完整/不确定时怎么办"）
  terse 那条是条件注入（只在对方连发时加），不能并进常驻块，单独精简保留。
"""
import re, shutil, time

P = r"E:\Users\zjx\Desktop\deepseek接QQ小号\plugins\astrbot_plugin_shihai_behavior\main.py"
raw = open(P, "rb").read()
bom = raw.startswith(b"\xef\xbb\xbf")
lines = raw.decode("utf-8-sig").split("\n")


def find_block(lines, keyword):
    """定位一条 req.system_prompt 追加语句：从关键词行向上找赋值行，向下找 ") 结尾行。"""
    kw = None
    for i, ln in enumerate(lines):
        if keyword in ln:
            kw = i
            break
    if kw is None:
        return None
    start = None
    for i in range(kw, max(0, kw - 12), -1):
        if "req.system_prompt = (str(req.system_prompt or \"\")" in lines[i] \
                or "req.system_prompt = (str(req.system_prompt or \"\")\n" in lines[i]:
            start = i
            break
    if start is None:
        return None
    end = None
    for j in range(kw, min(kw + 14, len(lines))):
        if lines[j].rstrip().endswith('")'):
            end = j
            break
    if end is None:
        return None
    return start, end


A_NEW = '''            # 【话怎么说】合并自两条踩坑：
            #   P-1113-B 一次只说一件事（18:20 把「回敬呲牙/17:12 冒头/明早七点半/九点提醒」
            #            四件事塞进一段；20:36 因为分不清 Eric/Echo 列了六句）
            #   P-1115   只用自己的口吻（回复里出现「用户：…」，把两个人的对话写成剧本，
            #            历史里有过这种样本就会自我强化）
            # 合并原因：两条都在管"话怎么出口"，分开写等于同一件事付两遍钱；
            # 语义逐条保留，判据（三件上限、不拆句、不替人配台词）一个没少。2026-11-20。
            req.system_prompt = (str(req.system_prompt or "")
                                 + "\\n\\n【话怎么说】最多讲三件事，每件说成一句完整的话。"
                                   "手上有好几件时先讲最要紧的那件，说完就停，"
                                   "剩下的等他问、或者下一条再说。别用一大段话证明自己、解释自己，"
                                   "也别为了显得短就把一句完整的话拆成两条发。"
                                   "聊天里只有你一个人在说话：不要写「用户：」「对方：」这类"
                                   "替别人配台词的格式，也不要自己编一句对方说的话再接话——"
                                   "那不是聊天，是剧本。")'''

B_NEW = '''            # 【材料怎么用】合并自两条踩坑：
            #   P-1113-C 别缝记忆（20:36 鑫鑫问「刚有人私聊你说什么」，她把 Eric 的自我介绍
            #            （20:28 私聊）和 Echo 的吃的话题（20:11 群聊）并成了一件）
            #   P-1119   看不懂就问（刷抖音时把 OCR 抄来的字当成"我懂了"，再编一段解释圆过去）
            # 合并原因：两条都在管"拿到不完整/不确定的信息时怎么办"——一个不许自己拼，
            # 一个不许自己编，收成一节判据更清楚。2026-11-20。
            req.system_prompt = (str(req.system_prompt or "")
                                 + "\\n\\n【材料怎么用】下面给的材料是不同时间、不同人、"
                                   "不同场合的事，每条都要分清是谁说的、在群里还是私聊、跟谁说的；"
                                   "两个人的事不能拼成一件，群聊内容不能当成私聊，"
                                   "私聊的内容也不能当成群聊。拿不准就先问一句，"
                                   "别自己圆成一段完整的叙述。"
                                   "看到你弄不明白的东西——不认识的说法、看不懂的梗、"
                                   "猜不出前因后果的事——直接问鑫鑫，并指到具体那一处"
                                   "（「XX 是什么意思」「哪一句对不上什么」），"
                                   "别编一个解释圆过去，也别笼统说「我不太懂」。")'''

TERSE_NEW = '''                # 2026-11-20 精简措辞（原 3 行 → 2 行，判据不变）。
                req.system_prompt = (str(req.system_prompt or "")
                                     + "\\n\\n【这一轮只回一句】20 字以内，"
                                       "别反问、别展开、别分点。")'''

# 倒序替换，避免前面的改动影响后面的行号
targets = []
for kw, new, name in (
    ("【这一轮只说一句】", TERSE_NEW, "terse"),
    ("【一次只说一件事】", A_NEW, "A"),
    ("【别缝记忆】", B_NEW, "B"),
    ("【只用自己的口吻】", None, "del-口吻"),
    ("【看不懂就问，别硬圆】", None, "del-看不懂"),
):
    pos = find_block(lines, kw)
    if pos is None:
        print("跳过（没找到）：", kw)
        continue
    targets.append((pos[0], pos[1], new, name, kw))

print("定位到 %d 块" % len(targets))
for s, e, new, name, kw in targets:
    print("  %-12s 第 %d~%d 行 %s" % (name, s + 1, e + 1, kw))

for s, e, new, name, kw in sorted(targets, key=lambda x: -x[0]):
    if new is None:
        del lines[s:e + 1]
        print("删除 %s（%d 行）" % (name, e - s + 1))
    else:
        lines[s:e + 1] = new.split("\n")
        print("替换 %s（%d 行 → %d 行）" % (name, e - s + 1, len(new.split("\n"))))

bak = P + ".bak_merge_" + time.strftime("%Y%m%d_%H%M%S")
shutil.copy2(P, bak)
txt = "\n".join(lines)
if bom:
    open(P, "wb").write(b"\xef\xbb\xbf" + txt.encode("utf-8"))
else:
    open(P, "w", encoding="utf-8", newline="\n").write(txt)
print("已写入，备份 ->", bak.split("\\")[-1])
