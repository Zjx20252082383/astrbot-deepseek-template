# -*- coding: utf-8 -*-
from pptx import Presentation
from pptx.util import Emu
p = r"E:\Users\zjx\Desktop\deepseek接QQ小号\core\识海_深度项目调研汇报.pptx"
prs = Presentation(p)

def fillinfo(sh):
    try:
        f = sh.fill
        if f.type is None:
            return "none"
        t = str(f.type)
        if "SOLID" in t:
            return "solid:" + str(f.fore_color.rgb)
        return t
    except Exception as e:
        return "err"

for idx in (1, 9, 14, 30, 31):
    s = prs.slides[idx-1]
    print("=== slide", idx)
    for sh in s.shapes:
        extra = ""
        if sh.has_text_frame and sh.text_frame.text.strip():
            extra = " | " + sh.text_frame.text[:24].replace("\n","/")
        print(f"  {sh.name[:20]:<22} box={round(sh.left/360000,1)},{round(sh.top/360000,1)},{round(sh.width/360000,1)},{round(sh.height/360000,1)} fill={fillinfo(sh)}{extra}")