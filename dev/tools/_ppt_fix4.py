# -*- coding: utf-8 -*-
from pptx import Presentation
from pptx.util import Cm, Pt
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import PP_ALIGN, MSO_ANCHOR

SRC=r"E:\Users\zjx\Desktop\deepseek接QQ小号\core\识海_深度项目调研汇报.pptx"
prs=Presentation(SRC)
FONT="微软雅黑"; DEEP=RGBColor(0x1F,0x4E,0x79); RED=RGBColor(0xC0,0x39,0x2B)
CARD=RGBColor(0xEA,0xF1,0xF8); MUTE=RGBColor(0x6B,0x73,0x7B); TXT=RGBColor(0x26,0x2B,0x33)

# page 10: fix wrap in card 02 solution
s=prs.slides[9]
for sh in s.shapes:
    if not sh.has_text_frame: continue
    for p in sh.text_frame.paragraphs:
        for r in p.runs:
            if r.text.startswith("ODE 情绪场 + Ego 闸门"):
                r.text="人格是连续状态而非台词；LLM 只负责措辞；关系权重 R 可否决指令，越狱不改人。"

# page 11: shorten 03 mech, add "改造后" strip per row
s=prs.slides[10]
for sh in s.shapes:
    if not sh.has_text_frame: continue
    for p in sh.text_frame.paragraphs:
        for r in p.runs:
            if r.text.endswith("分段丢弃防击穿。"):
                r.text=r.text.replace("分段丢弃防击穿。","分段丢弃防击穿")

ys=[4.55,7.65,10.75,13.85]
after=["她说「上周你说过怕黑」，而不是「我们刚认识吧」。",
       "被冒犯时会真的冷下来，也能说清为什么。",
       "聊一小时不涨价，月底账单还看得懂。",
       "知道对面是 AI，也知道数据在自己硬盘里。"]
for y,txt in zip(ys,after):
    bar=s.shapes.add_shape(MSO_SHAPE.RECTANGLE,Cm(10.85),Cm(y+1.88),Cm(21.3),Cm(0.92))
    bar.fill.solid(); bar.fill.fore_color.rgb=CARD; bar.line.fill.background(); bar.shadow.inherit=False
    f=bar.text_frame; f.word_wrap=True
    f.margin_left=Cm(0.25); f.margin_top=Cm(0.02); f.margin_bottom=Cm(0.02)
    p=f.paragraphs[0]; p.line_spacing=1.0
    r=p.add_run(); r.text="改造后："; r.font.name=FONT; r.font.size=Pt(10.5); r.font.bold=True; r.font.color.rgb=RED
    r2=p.add_run(); r2.text=txt; r2.font.name=FONT; r2.font.size=Pt(10); r2.font.color.rgb=TXT

prs.save(SRC)
print("ok")