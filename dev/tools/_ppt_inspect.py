# -*- coding: utf-8 -*-
from pptx import Presentation
p=r"E:\Users\zjx\Desktop\deepseek接QQ小号\core\识海_深度项目调研汇报.pptx"
prs=Presentation(p)
for idx in (4,6,9):
    s=prs.slides[idx-1]
    print("=== slide",idx)
    for sh in s.shapes:
        if sh.has_table:
            t=sh.table
            print("TABLE",len(t.rows),"x",len(t.columns),"box",round(sh.left/360000,1),round(sh.top/360000,1),round(sh.width/360000,1),round(sh.height/360000,1))
            for r in range(len(t.rows)):
                print(" R%d:"%r, " | ".join(t.cell(r,c).text.replace("\n"," ")[:28] for c in range(len(t.columns))))
        elif sh.has_text_frame and sh.text_frame.text.strip():
            print("TXT",round(sh.left/360000,1),round(sh.top/360000,1),round(sh.width/360000,1),round(sh.height/360000,1),":",sh.text_frame.text[:220].replace("\n"," / "))