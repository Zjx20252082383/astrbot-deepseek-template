# -*- coding: utf-8 -*-
from pptx import Presentation
from pptx.util import Cm
from pptx.enum.text import PP_ALIGN
prs=Presentation(r"E:\Users\zjx\Desktop\deepseek接QQ小号\core\识海_深度项目调研汇报.pptx")
s=prs.slides[10]
for sh in s.shapes:
    if sh.has_text_frame and sh.text_frame.text.startswith("改造后"):
        for p in sh.text_frame.paragraphs:
            p.alignment=PP_ALIGN.LEFT
prs.save(r"E:\Users\zjx\Desktop\deepseek接QQ小号\core\识海_深度项目调研汇报.pptx")
print("ok")