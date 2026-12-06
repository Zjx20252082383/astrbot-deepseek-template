# -*- coding: utf-8 -*-
from pptx import Presentation
prs=Presentation(r"E:\Users\zjx\Desktop\deepseek接QQ小号\core\识海_深度项目调研汇报.pptx")
fix={8:("市场调研（二）：竞品定位矩阵","市场调研（三）：竞品定位矩阵"),
     9:("市场调研（三）：记忆 / 情绪 / 执行三维对比","市场调研（四）：记忆 / 情绪 / 执行三维对比")}
for idx,(a,b) in fix.items():
    s=prs.slides[idx-1]
    for sh in s.shapes:
        if sh.has_text_frame and a in sh.text_frame.text:
            p=sh.text_frame.paragraphs[0]
            p.runs[0].text=b
            for r in p.runs[1:]: r._r.getparent().remove(r._r)
            print("fixed", idx)
prs.save(r"E:\Users\zjx\Desktop\deepseek接QQ小号\core\识海_深度项目调研汇报.pptx")