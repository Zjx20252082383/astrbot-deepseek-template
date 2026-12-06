# -*- coding: utf-8 -*-
import copy
from pptx import Presentation
p=r"E:\Users\zjx\Desktop\deepseek接QQ小号\core\识海_深度项目调研汇报.pptx"
prs=Presentation(p)
s=prs.slides[2]
tf=None
for sh in s.shapes:
    if sh.has_text_frame and "01" in sh.text_frame.text and sh.width>20000000:
        tf=sh.text_frame; break
last=tf.paragraphs[-1]
newp=copy.deepcopy(last._p)
last._p.addnext(newp)
from pptx.text.text import _Paragraph
para=_Paragraph(newp, tf)
for r in para.runs:
    r.text=""
runs=list(para.runs)
texts=["▪ 07　","竞品对比与六大壁垒","  架构 / 记忆 / 行为 / 成本 / 观测 / 生态"]
for i,r in enumerate(runs[:3]):
    r.text=texts[i]
prs.save(p)
print("ok")