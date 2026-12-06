# -*- coding: utf-8 -*-
from pptx import Presentation
from pptx.util import Cm, Pt
from pptx.dml.color import RGBColor
from pptx.enum.text import PP_ALIGN, MSO_ANCHOR

SRC=r"E:\Users\zjx\Desktop\deepseek接QQ小号\core\识海_深度项目调研汇报.pptx"
prs=Presentation(SRC)
s=prs.slides[9]
MUTE=RGBColor(0x6B,0x73,0x7B); RED=RGBColor(0xC0,0x39,0x2B); BLUE=RGBColor(0x2F,0x6F,0xB0); TXT=RGBColor(0x26,0x2B,0x33)

for sh in s.shapes:
    if not sh.has_text_frame: continue
    for p in sh.text_frame.paragraphs:
        for r in p.runs:
            if r.text.startswith("三元组 + 原文锚点"):
                r.text="三元组 + 原文锚点；SQLite 落盘可导出，不按「记多少」收费"
            if r.text.startswith("双重闸门、过载切断"):
                r.text="双重闸门与过载切断；时长提醒、情绪干预留痕可审计"

ev=[(2.08,"证据：猫箱、星野评论区高频词；36 氪 2026-11 访谈，有用户累计充值 5000 元。",RED),
    (12.62,"证据：豆包 2026-07-15 下线公告、10-15 数据销毁；猫箱迁移说明未承诺记忆等价。",BLUE),
    (23.16,"证据：办法三项硬性义务——2 小时提醒、极端情绪干预、未成年人禁虚拟伴侣。",RED)]
for x,txt,clr in ev:
    f=s.shapes.add_textbox(Cm(x),Cm(10.35),Cm(8.76),Cm(1.45)).text_frame
    f.word_wrap=True; f.margin_left=Cm(0.05); f.margin_right=Cm(0.05)
    p=f.paragraphs[0]; p.line_spacing=1.15
    r=p.add_run(); r.text="▍ "; r.font.name="微软雅黑"; r.font.size=Pt(11); r.font.bold=True; r.font.color.rgb=clr
    r2=p.add_run(); r2.text=txt.replace("证据：",""); r2.font.name="微软雅黑"; r2.font.size=Pt(10.5); r2.font.color.rgb=MUTE
    # prefix label above
prs.save(SRC)
print("ok")