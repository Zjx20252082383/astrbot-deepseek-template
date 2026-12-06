# -*- coding: utf-8 -*-
from pptx import Presentation
from pptx.util import Cm
prs=Presentation(r"E:\Users\zjx\Desktop\deepseek接QQ小号\core\识海_深度项目调研汇报.pptx")
s=prs.slides[6]
for sh in s.shapes:
    if sh.has_text_frame and sh.top>Cm(12):
        tf=sh.text_frame
        for p in list(tf.paragraphs):
            if p.runs and p.runs[0].text.startswith("800 万台"):
                p._p.getparent().remove(p._p); print("removed from stat")
    if sh.has_text_frame and sh.top<Cm(12):
        for p in sh.text_frame.paragraphs:
            for r in p.runs:
                if r.text.startswith("全球陪伴机器人保有量"):
                    r.text="全球陪伴机器人保有量（中研普华 2025）；探索完即闲置，二手转卖多。"
prs.save(r"E:\Users\zjx\Desktop\deepseek接QQ小号\core\识海_深度项目调研汇报.pptx")
print("ok")