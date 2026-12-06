# -*- coding: utf-8 -*-
from pptx import Presentation
p=r"E:\Users\zjx\Desktop\deepseek接QQ小号\core\识海_深度项目调研汇报.pptx"
prs=Presentation(p)
print("count", len(prs.slides))
for i,s in enumerate(prs.slides,1):
    title=""
    for sh in s.shapes:
        if sh.has_text_frame and sh.text_frame.text.strip():
            if sh.top is not None and sh.top < 400000 and sh.width > 5000000:
                title=sh.text_frame.text.replace("\n"," ")[:52]; break
    if not title:
        for sh in s.shapes:
            if sh.has_text_frame and sh.text_frame.text.strip():
                title=sh.text_frame.text.replace("\n"," ")[:52]; break
    print(i, "|", title)