from pptx import Presentation
from pptx.util import Cm
prs=Presentation(r"E:\Users\zjx\Desktop\deepseek接QQ小号\core\识海_深度项目调研汇报.pptx")
for i,s in enumerate(prs.slides,1):
    title=""
    num=""
    for sh in s.shapes:
        if sh.has_text_frame:
            if abs(sh.top-Cm(0.3))<Cm(0.2) and abs(sh.left-Cm(1.4))<Cm(0.3): title=sh.text_frame.text.replace("\n"," ")[:30]
            if abs(sh.left-Cm(31.5))<Cm(0.3) and abs(sh.top-Cm(17.9))<Cm(0.4): num=sh.text_frame.text
    print(i, num, title)