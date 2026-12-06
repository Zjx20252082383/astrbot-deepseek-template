# -*- coding: utf-8 -*-
from pptx import Presentation
prs=Presentation(r"E:\Users\zjx\Desktop\deepseek接QQ小号\core\识海_深度项目调研汇报.pptx")
s=prs.slides[9]
for sh in s.shapes:
    if not sh.has_text_frame: continue
    for p in sh.text_frame.paragraphs:
        for r in p.runs:
            if r.text.startswith("「一直按预设角色卡执行"):
                r.text="「一直按预设角色卡执行，聊久了模式就固定」；群里一本正经编出不存在的技能，有人照着打，死了好几次都没怀疑是它。"
prs.save(r"E:\Users\zjx\Desktop\deepseek接QQ小号\core\识海_深度项目调研汇报.pptx")
print("ok")