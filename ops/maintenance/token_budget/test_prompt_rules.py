# -*- coding: utf-8 -*-
"""踩坑场景测试：合并成两块之后，五条判据一条都不能少。

做法不是"读代码看着像"，而是把合并后的 system 文本真的拼出来（直接跑
main.py 里那些代码路径太重），这里改为对合并后的字符串常量做判据断言：
每条判据都对应一个踩坑案例，缺任何一条都会让那个坑重新出现。

判据清单（编号见 _merge_system_rules.py 顶部）：
  P-1113-A 这一轮只回一句 → 含"只回一句"+"20 字"
  P-1113-B 一次只说一件事 → 含"最多讲三件事"+"说完就停"+"拆成两条"
  P-1113-C 别缝记忆       → 含"两个人的事不能拼成一件"+"群聊内容不能当成私聊"
  P-1115  只用自己的口吻   → 含"「用户：」"+"剧本"
  P-1119  看不懂就问       → 含"哪一句对不上"+"别编一个解释圆过去"
"""
import ast, re, sys

P = r"E:\Users\zjx\Desktop\deepseek接QQ小号\plugins\astrbot_plugin_shihai_behavior\main.py"
src = open(P, encoding="utf-8-sig").read()
tree = ast.parse(src)

# 把 main.py 里所有字符串常量拼成一个大文本，再逐条断言判据
big = []
for node in ast.walk(tree):
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        big.append(node.value)
text = "\n".join(big)

CASES = [
    ("P-1113-A 这一轮只回一句", ["只回一句", "20 字", "别反问"]),
    ("P-1113-B 一次只说一件事", ["最多讲三件事", "一句完整的话", "说完就停", "拆成两条"]),
    ("P-1113-C 别缝记忆", ["两个人的事不能拼成一件", "群聊内容不能当成私聊",
                          "私聊的内容也不能当成群聊", "拿不准就先问一句"]),
    ("P-1115 只用自己的口吻", ["「用户：」", "替别人配台词", "剧本"]),
    ("P-1119 看不懂就问", ["哪一句对不上", "别编一个解释圆过去", "别笼统说"]),
]

fail = 0
for name, keys in CASES:
    missing = [k for k in keys if k not in text]
    if missing:
        print("[缺] %s → 少了：%s" % (name, "、".join(missing)))
        fail += 1
    else:
        print("[过] %s（%d 条判据都在）" % (name, len(keys)))

# 反向断言：被删掉的旧块标题不应该再出现在 system 里（避免重复注入）
for gone in ("【一次只说一件事】", "【别缝记忆】", "【只用自己的口吻】", "【看不懂就问，别硬圆】"):
    if gone in text:
        print("[残] 旧块标题还在：", gone)
        fail += 1

print("\n合并后两块：话怎么说 / 材料怎么用；terse 条件注入保留。失败 %d" % fail)
raise SystemExit(1 if fail else 0)
