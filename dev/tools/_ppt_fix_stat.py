# -*- coding: utf-8 -*-
from pptx import Presentation
SRC=r"E:\Users\zjx\Desktop\deepseek接QQ小号\core\识海_深度项目调研汇报.pptx"
prs=Presentation(SRC)
s=prs.slides[32]
for sh in s.shapes:
    if sh.has_text_frame:
        for p in sh.text_frame.paragraphs:
            for r in p.runs:
                if r.text.strip()=="≈40% →":
                    r.text="≈40%"
                if r.text.strip()=="缓存命中率，前缀不重写":
                    r.text="改前请求级命中率，前缀固定后明显提升"
prs.save(SRC)
print("ok")