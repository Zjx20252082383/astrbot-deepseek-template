# -*- coding: utf-8 -*-
import os
from pptx import Presentation
from pptx.util import Cm, Pt
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import PP_ALIGN, MSO_ANCHOR

SRC=r"E:\Users\zjx\Desktop\deepseek接QQ小号\core\识海_深度项目调研汇报.pptx"
prs=Presentation(SRC)
FONT="微软雅黑"; MUTE=RGBColor(0x6B,0x73,0x7B); RED=RGBColor(0xC0,0x39,0x2B); TXT=RGBColor(0x26,0x2B,0x33)

FOOT={
 30:"代价：人设不稳、无法解释、一推就倒。",
 31:"代价：越聊越贵、越聊越忘，记回来的还是碎片。",
 32:"代价：要么冷场，要么打扰，用户很快关掉主动。",
 33:"代价：体验被砍、账单对不上，降本说不清。",
 34:"代价：用户不敢信，团队无法验收。",
 35:"代价：只会应答，不会求证，也走不出对话框。",
}

# 修掉一处换行后只剩句号的“孤字”
for s in prs.slides:
    for sh in s.shapes:
        if sh.has_text_frame and "引用可追溯到具体一句" in sh.text_frame.text:
            for p in sh.text_frame.paragraphs:
                for r in p.runs:
                    if "引用可追溯到具体一句" in r.text:
                        r.text=r.text.replace("引用可追溯到具体一句","引用可追溯")
                        if r.text.strip().endswith("。"):
                            r.text=r.text.replace("。","")

for i,text in FOOT.items():
    s=prs.slides[i-1]
    # 分隔线
    ln=s.shapes.add_shape(MSO_SHAPE.RECTANGLE,Cm(1.8),Cm(10.35),Cm(12.6),Cm(0.05))
    ln.fill.solid(); ln.fill.fore_color.rgb=RGBColor(0xD5,0xDE,0xE8); ln.line.fill.background(); ln.shadow.inherit=False
    f=s.shapes.add_textbox(Cm(1.8),Cm(10.5),Cm(12.6),Cm(1.05)).text_frame
    f.word_wrap=True; f.margin_left=Cm(0.05); f.margin_right=Cm(0.05)
    f.margin_top=Cm(0); f.margin_bottom=Cm(0)
    p=f.paragraphs[0]; p.line_spacing=1.0
    r=p.add_run(); r.text=text; r.font.name=FONT; r.font.size=Pt(11.5)
    r.font.bold=True; r.font.color.rgb=RED; r.font.italic=True

prs.save(SRC)
print("patched", os.path.getsize(SRC))