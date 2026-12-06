from pptx import Presentation
from pptx.util import Cm
prs=Presentation(r"E:\Users\zjx\Desktop\deepseek接QQ小号\core\识海_深度项目调研汇报.pptx")
s=prs.slides[9]
for sh in s.shapes:
    print(sh.shape_type, round(sh.left/Cm(1),2), round(sh.top/Cm(1),2), round(sh.width/Cm(1),2), round(sh.height/Cm(1),2), (sh.text_frame.text[:22] if sh.has_text_frame else ""))