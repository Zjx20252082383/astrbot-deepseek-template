# -*- coding: utf-8 -*-
from pptx import Presentation
p=r"E:\Users\zjx\Desktop\deepseek接QQ小号\core\识海_深度项目调研汇报.pptx"
s=Presentation(p).slides[2]
for sh in s.shapes:
    if sh.has_text_frame and sh.text_frame.text.strip():
        print("BOX", round(sh.left/360000,1), round(sh.top/360000,1), round(sh.width/360000,1), round(sh.height/360000,1))
        print(sh.text_frame.text)
        for p2 in sh.text_frame.paragraphs:
            sz=[r.font.size.pt if r.font.size else None for r in p2.runs]
            print("  para", sz, p2.text[:60])