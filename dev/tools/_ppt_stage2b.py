# -*- coding: utf-8 -*-
import os
from pptx import Presentation
from pptx.util import Cm, Pt
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import PP_ALIGN, MSO_ANCHOR

BASE=r"E:\Users\zjx\Desktop\deepseek接QQ小号"
TMP=os.path.join(BASE,"tools","_stage2.pptx")
SRC=os.path.join(BASE,"core","识海_深度项目调研汇报.pptx")
prs=Presentation(TMP)
FONT="微软雅黑"
BLUE=RGBColor(0x2F,0x6F,0xB0); DEEP=RGBColor(0x1F,0x4E,0x79); RED=RGBColor(0xC0,0x39,0x2B)
CARD=RGBColor(0xEA,0xF1,0xF8); TXT=RGBColor(0x26,0x2B,0x33); MUTE=RGBColor(0x6B,0x73,0x7B)
WHITE=RGBColor(0xFF,0xFF,0xFF); PALE=RGBColor(0xCF,0xE0,0xF2); LINE=RGBColor(0xB7,0xCB,0xDF)

def rect(s,x,y,w,h,f):
    sh=s.shapes.add_shape(MSO_SHAPE.RECTANGLE,Cm(x),Cm(y),Cm(w),Cm(h))
    sh.fill.solid(); sh.fill.fore_color.rgb=f; sh.line.fill.background(); sh.shadow.inherit=False; return sh
def tb(s,x,y,w,h,anchor=MSO_ANCHOR.TOP):
    t=s.shapes.add_textbox(Cm(x),Cm(y),Cm(w),Cm(h)); f=t.text_frame
    f.word_wrap=True; f.vertical_anchor=anchor
    f.margin_left=Cm(0.05); f.margin_right=Cm(0.05); f.margin_top=Cm(0.02); f.margin_bottom=Cm(0.02); return f
def para(f,first=False,space_before=0,line=1.12,align=PP_ALIGN.LEFT):
    p=f.paragraphs[0] if first else f.add_paragraph()
    p.alignment=align; p.space_before=Pt(space_before); p.space_after=Pt(0); p.line_spacing=line; return p
def run(p,t,size,bold=False,color=TXT):
    r=p.add_run(); r.text=t; r.font.name=FONT; r.font.size=Pt(size); r.font.bold=bold; r.font.color.rgb=color
def header(s,title,label):
    rect(s,0,0,33.87,19.05,WHITE); rect(s,0,0,33.87,2.9,BLUE); rect(s,0,2.9,33.87,0.2,RED)
    t=tb(s,1.4,0.35,28.3,2.2,MSO_ANCHOR.MIDDLE); run(para(t,True,line=1.0),title,23,True,WHITE)
    l=tb(s,25.3,0.35,7.4,2.2,MSO_ANCHOR.MIDDLE); run(para(l,True,align=PP_ALIGN.RIGHT,line=1.0),label,11,False,PALE)

layout=prs.slide_layouts[6]

# ================= page A: four pains =================
s=prs.slides.add_slide(layout)
header(s,"养鱼四痛：真实反馈里的四个断点","Field Notes")
f=tb(s,1.4,3.3,30.6,1.25)
p=para(f,True,line=1.1); run(p,"社区里被吐槽最多的不是「不够聪明」，而是「记不住、不像人、太贵、随时可能没」。",12.5,True,DEEP)

cards=[
 ("01","失忆：每次醒来都是陌生人","「一小时养鱼，第一天就失忆」——刚部署完兴冲冲去聊，转头就忘；有人试着让它叫「爸爸」，被拒后才反应过来，自己要的是一个「爱我的存在」，而失忆让这个存在瞬间崩塌。",
  "记忆图谱 + 原文锚点：Fact / Event 分桶，带权重与时间；聊天原文进 SQLite + FTS5，换会话、换模型都能回捞。"),
 ("02","演技：情感是演出来的，人设还僵","「一直按预设角色卡执行，聊久了模式就固定」；群聊里一本正经编出不存在的技能，「照着搭配去打，死了好几次都没怀疑过它」。",
  "ODE 情绪场 + Ego 闸门：人格是连续状态而非台词；LLM 只负责「怎么说」，关系权重 R 对指令有否决权，越狱不改人。"),
 ("03","烧钱：越聊越亏，付费像绑架","「免费版聊两句就要收费」「不更新直接锁功能」；玩家实测直播 30 分钟消耗 8600 万 Token，99.8% 是缓存命中，实际仍花 2 元。",
  "工具 RAG + 前缀缓存 + 分段丢弃：等效输入降 72%；11 天 4,231 笔实测 56.86 元，日均 5.17 元，账单可对账。"),
 ("04","合规：封号与边界，一步踩空全没","「第三方 QQ 接入本就有风控」，已有小号被封；让角色叫「爸爸」在部分用户中引发明显不适——边界感比自由度更难做。",
  "AI 标识 + 守护层 + 本地数据目录：身份、时长、情绪三件套内置；关系资产留在本地，账号风险不等于关系归零。"),
]
pos=[(1.4,4.85),(17.2,4.85),(1.4,11.0),(17.2,11.0)]
for (x,y),(no,ttl,quote,ans) in zip(pos,cards):
    rect(s,x,y,15.0,5.85,CARD); rect(s,x,y,0.22,5.85,RED)
    f=tb(s,x+0.6,y+0.28,13.9,1.25)
    p=para(f,True,line=1.0); run(p,no+"　",15,True,RED); run(p,ttl,14,True,DEEP)
    f=tb(s,x+0.6,y+1.62,13.9,2.05)
    p=para(f,True,line=1.18); run(p,quote,10.5,False,TXT)
    rect(s,x+0.6,y+3.82,13.6,0.04,LINE)
    f=tb(s,x+0.6,y+4.0,13.9,1.65)
    p=para(f,True,line=1.16); run(p,"识海：",11,True,DEEP); run(p,ans,10.5,False,TXT)

f=tb(s,1.4,17.15,30.6,1.2); p=para(f,True,line=1.1)
run(p,"四痛共同指向一件事：大多数项目只有「角色卡 + 记忆插件」，没有承接关系的底层设施。",11.5,True,DEEP)

# ================= page B: mapping =================
s=prs.slides.add_slide(layout)
header(s,"把吐槽翻译成架构：四痛对应四层","Mapping")
f=tb(s,1.4,3.3,30.6,1.15)
p=para(f,True,line=1.1); run(p,"每一条抱怨都能落到一个具体模块和一条可验证证据——不是「我们更懂情感」，是「这里有方程和账单」。",12.5,True,DEEP)

rows=[
 ("01","失忆","「第二天就忘」「养了一小时，人没了」",
  "记忆层：三元组 + 原文锚点 + 双轨遗忘，重要的事不衰减，噪音自己退场。",
  "2351 节点星云可逐点回查；原文用 FTS5 回捞，引用能指到具体一句。"),
 ("02","演技","「按角色卡演」「攻略瞎编」「一改提示词就变人」",
  "动力学内核：z(t) 由 ODE 推进，情绪有惯性、有内耗；Ego 闸门决定「说不说」。",
  "同刺激序列轨迹可复现；强制「离开」Prompt 被 R 权重否决；sad=0.9872 可回放。"),
 ("03","烧钱","「聊两句就收费」「更新锁功能」「直播烧 Token」",
  "成本层：工具 RAG 72→6+10、固定前缀保缓存、分段丢弃防击穿。",
  "等效输入降 72%；11 天 4,231 笔、56.86 元；55% 小额请求只占 7.5% 成本。"),
 ("04","合规","「小号被封」「叫爸爸很怪」「说没就没」",
  "边界层：AI 身份标识、时长与情绪干预、未成年模式；数据与人格都放本地。",
  "仓库零密钥零号段；三项开关留痕可审计；人格与记忆可导出、可迁移。"),
]
ys=[4.55,7.65,10.75,13.85]
for (no,pain,quote,mech,ev),y in zip(rows,ys):
    rect(s,1.4,y,30.9,2.95,CARD); rect(s,1.4,y,0.2,2.95,RED)
    f=tb(s,1.75,y+0.25,1.3,2.4,MSO_ANCHOR.MIDDLE)
    p=para(f,True,line=1.0); run(p,no,17,True,RED)
    f=tb(s,3.1,y+0.28,7.3,2.45)
    p=para(f,True,line=1.05); run(p,pain,12.5,True,DEEP)
    p2=para(f,False,4,1.12); run(p2,quote,9.5,False,MUTE)
    rect(s,10.6,y+0.35,0.04,2.25,LINE)
    f=tb(s,10.9,y+0.3,11.3,2.4)
    p=para(f,True,line=1.14); run(p,mech,10.5,False,TXT)
    rect(s,22.4,y+0.35,0.04,2.25,LINE)
    f=tb(s,22.7,y+0.3,9.4,2.4)
    p=para(f,True,line=1.14); run(p,ev,10,False,MUTE)

f=tb(s,1.4,17.05,30.6,1.3); p=para(f,True,line=1.1)
run(p,"结论：他们骂的是「假连续、假性格、真收费、真风险」；我们做的是「真状态、真记忆、真成本、真边界」。",11.5,True,DEEP)

# reorder: last two -> positions 10 and 11
lst=prs.slides._sldIdLst
ids=list(lst)
a,b=ids[-2],ids[-1]
lst.remove(a); lst.insert(9,a)
lst.remove(b); lst.insert(10,b)

for i,s in enumerate(prs.slides,start=1):
    if i<3: continue
    for sh in s.shapes:
        if sh.has_text_frame and abs(sh.left-Cm(31.5))<Cm(0.3) and abs(sh.top-Cm(17.9))<Cm(0.4):
            p=sh.text_frame.paragraphs[0]
            if p.runs: p.runs[0].text=str(i-2)
            else: sh.text_frame.text=str(i-2)

prs.save(SRC)
print("final slides", len(prs.slides))