# -*- coding: utf-8 -*-
from pptx import Presentation
from pptx.util import Cm, Pt
from pptx.dml.color import RGBColor
from pptx.enum.text import PP_ALIGN
prs=Presentation(r"E:\Users\zjx\Desktop\deepseek接QQ小号\core\识海_深度项目调研汇报.pptx")
MUTE=RGBColor(0x6B,0x73,0x7B)
for i in (7,10,11):
    s=prs.slides[i-1]
    has=False
    for sh in s.shapes:
        if sh.has_text_frame and abs(sh.left-Cm(31.5))<Cm(0.3) and abs(sh.top-Cm(17.9))<Cm(0.4): has=True
    if not has:
        t=s.shapes.add_textbox(Cm(31.5),Cm(17.85),Cm(1.8),Cm(0.9))
        f=t.text_frame; f.word_wrap=False
        p=f.paragraphs[0]; p.alignment=PP_ALIGN.RIGHT
        r=p.add_run(); r.text=str(i-2); r.font.name="微软雅黑"; r.font.size=Pt(10); r.font.color.rgb=MUTE
        print("added", i, i-2)
prs.save(r"E:\Users\zjx\Desktop\deepseek接QQ小号\core\识海_深度项目调研汇报.pptx")
print("done")