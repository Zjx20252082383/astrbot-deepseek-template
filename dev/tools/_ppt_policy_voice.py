# -*- coding: utf-8 -*-
import copy, shutil, os
from pptx import Presentation
from pptx.util import Cm, Pt
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import PP_ALIGN, MSO_ANCHOR

BASE=r"E:\Users\zjx\Desktop\deepseek接QQ小号"
SRC=os.path.join(BASE,"core","识海_深度项目调研汇报.pptx")
BAK=os.path.join(BASE,"backups","识海_深度项目调研汇报_pre_政策痛点_20261120.pptx")
shutil.copy2(SRC,BAK)

FONT="微软雅黑"
BLUE=RGBColor(0x2F,0x6F,0xB0); DEEP=RGBColor(0x1F,0x4E,0x79); RED=RGBColor(0xC0,0x39,0x2B)
CARD=RGBColor(0xEA,0xF1,0xF8); TXT=RGBColor(0x26,0x2B,0x33); MUTE=RGBColor(0x6B,0x73,0x7B)
WHITE=RGBColor(0xFF,0xFF,0xFF); PALE=RGBColor(0xCF,0xE0,0xF2); GREEN=RGBColor(0x3F,0x9E,0x57)

prs=Presentation(SRC)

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

def set_cell(cell,text,size=None):
    tf=cell.text_frame
    p=tf.paragraphs[0]
    if not p.runs: p.add_run()
    p.runs[0].text=text
    for r in p.runs[1:]: r._r.getparent().remove(r._r)
    for extra in tf.paragraphs[1:]: extra._p.getparent().remove(extra._p)
    if size: p.runs[0].font.size=Pt(size)

# ---------- slide 4: policy table ----------
s=prs.slides[3]
for sh in s.shapes:
    if sh.has_text_frame and sh.text_frame.text.startswith("政策分析"):
        p=sh.text_frame.paragraphs[0]
        p.runs[0].text="政策分析：从「人工智能+」到拟人化互动专项规范"
    if sh.has_table:
        t=sh.table
        tr=t._tbl.tr_lst[-1]
        t._tbl.append(copy.deepcopy(tr))
        table=sh.table
        rows=[("国务院《关于深入实施「人工智能+」行动的意见》 国发〔2025〕",
               "2025-08",
               "到 2027 年 AI 与六大重点领域深度融合；智能经济与有温度的服务同向，陪伴型产品获得政策合法的产业位置。"),
              ("四部门《人工智能生成合成内容标识办法》 配套强制性国标",
               "2025-09-01 施行",
               "显式 + 隐式标识，AI 身份必须可被感知；应用分发平台上架审核需说明是否提供生成合成服务。"),
              ("网信办《人工智能拟人化互动服务管理暂行办法》 征求意见",
               "2025-12-27",
               "首次把「模拟人格 + 持续情感互动」定义为独立业态；确立包容审慎、分类分级、不得诱导沉迷的监管基调。"),
              ("同上，五部门正式公布并施行",
               "2026-04 公布\n2026-07-15 施行",
               "未成年人禁虚拟亲属/伴侣，未满 14 岁须监护人同意；连续 2 小时提示；极端情绪须干预；交互数据不得擅自外供；百万用户须评估备案。")]
        for i,(a,b,c) in enumerate(rows,start=1):
            set_cell(table.cell(i,0),a,11.5)
            set_cell(table.cell(i,1),b,11)
            set_cell(table.cell(i,2),c,11.5)
        table.rows[0].height=Cm(0.95)
        for i in range(1,5): table.rows[i].height=Cm(2.0)
    if sh.has_text_frame and sh.text_frame.text.startswith("▪ 机会"):
        tf=sh.text_frame
        for p in list(tf.paragraphs)[1:]: p._p.getparent().remove(p._p)
        p0=tf.paragraphs[0]; p0.runs[0].text="▪ 机会　2025-08「人工智能+」与 2026「十五五」同向：智能经济要有温度，陪伴型智能体第一次有了正式业态名分。"
        for txt in ["▪ 合规硬约束　未成年人禁虚拟伴侣；连续 2 小时提醒；极端情绪干预；交互数据不得擅自外供；百万用户须安全评估与算法备案。",
                    "▪ 我们的对应　AI 身份标注、双重闸门与过载切断、本地数据目录、时长与情绪干预可审计——不是事后补丁，是架构里长出来的。"]:
            p=para(tf,False,6,1.15); run(p,txt,11.5,False,TXT)

# ---------- slide 9: pain points ----------
s=prs.slides[8]
m={
 (2.0,4.2):("记忆",None), (2.1,6.1):("记忆是「租」来的",None),
 (2.1,7.5):("「失忆 / 记不住 / 吞设定」是评论区高频词；记忆增强被做成月付会员，有用户累计 5000 元「买断」一段记忆。",None),
 (2.1,12.4):("本地记忆资产",None), (2.1,13.8):("三元组 + 原文锚点；SQLite 落盘，导出即带走，不按「记多少」收费",None),
 (12.6,4.2):("归属",None), (12.6,6.1):("人设说没就没",None),
 (12.6,7.5):("2026-07-15 豆包、千问智能体下线，10-15 数据销毁；迁到猫箱后用户说「那只是顶着同一个名字的陌生人」。",None),
 (12.6,12.4):("人格与记忆可搬走",None), (12.6,13.8):("ODE 状态 + 本地人格文件；换前端、换模型，人还是那个人",None),
 (23.1,4.2):("可信",None), (23.2,6.1):("越像人，越危险",None),
 (23.2,7.5):("办法禁止诱导依赖与情感操纵；未成年禁虚拟伴侣；超 2 小时须提醒；极端情绪须干预并联络紧急联系人。",None),
 (23.2,12.4):("守护层 + 合规开关",None), (23.2,13.8):("双重闸门、过载切断；时长提醒与情绪干预留痕、可审计",None),
}
for sh in s.shapes:
    if sh.has_text_frame:
        key=(round(sh.left/360000,1),round(sh.top/360000,1))
        if key in m:
            txt,_=m[key]
            p=sh.text_frame.paragraphs[0]
            p.runs[0].text=txt
            for r in p.runs[1:]: r._r.getparent().remove(r._r)
            for extra in sh.text_frame.paragraphs[1:]: extra._p.getparent().remove(extra._p)
    if sh.has_text_frame and sh.text_frame.text.startswith("痛点分析"):
        p=sh.text_frame.paragraphs[0]
        p.runs[0].text="痛点分析：记忆、归属、可信——三类结构性缺口"

# ---------- new page: market 2026 ----------
layout=prs.slide_layouts[6]
s=prs.slides.add_slide(layout)
header(s,"市场调研（二）：退潮之后，真实的盘子","Market")
f=tb(s,1.4,3.35,30.6,1.3)
p=para(f,True,line=1.1); run(p,"需求被验证、供给被证伪：竞争点从「谁会演」转向「谁算得过来、谁合得规、谁能让人把人格带走」。",13,True,DEEP)

rect(s,1.4,5.0,14.9,6.3,CARD); rect(s,1.4,5.0,14.9,1.15,RED)
ht=tb(s,1.75,5.05,13.5,1.0,MSO_ANCHOR.MIDDLE); run(para(ht,True,line=1.0),"赛道：需求真实，增长停摆",13,True,WHITE)
f=tb(s,1.75,6.4,14.2,4.75)
items=[("7187 万　","AI 社交互动月活（QuestMobile 2025-06），2025-08 环比 -0.2%；头部区间 100–500 万，复合增长率 -12%。"),
       ("488 / 472 万　","星野 / 猫箱月活（2025-11）；X EVA 181 万、筑梦岛 60 万。"),
       ("2.2 亿次　","全球下载；300+ 应用在营，2025 年新上线 128 款。"),
       ("70 分钟　","星野 + Talkie 用户日均时长，前九月收入约 1.2 亿元。")]
first=True
for lead,body in items:
    p=para(f,first,0 if first else 8,1.16); run(p,lead,12,True,RED); run(p,body,11,False,TXT); first=False

rect(s,17.6,5.0,14.9,6.3,CARD); rect(s,17.6,5.0,14.9,1.15,BLUE)
ht=tb(s,17.95,5.05,13.5,1.0,MSO_ANCHOR.MIDDLE); run(para(ht,True,line=1.0),"生意：收入在涨，亏损也在涨",13,True,WHITE)
f=tb(s,17.95,6.4,14.2,4.75)
items=[("2200 万美元　","猫箱 iOS 内购累计；2026Q1 居中国 iOS AI 应用收入第一。"),
       ("25 / 328 元　","猫箱连续包月 25 元、猫粮 100 粒 = 1 元；EVE 月卡最高 328 元，本质是 Token 预付费。"),
       ("18 亿元　","MiniMax 2025 年亏损；30 元级订阅覆盖不了规模化推理成本。"),
       ("2026-07-15　","豆包、千问智能体下线，10-15 数据销毁；迁猫箱后记忆不等价。")]
first=True
for lead,body in items:
    p=para(f,first,0 if first else 8,1.16); run(p,lead,12,True,DEEP); run(p,body,11,False,TXT); first=False

stats=[("7187 万","月活，环比 -0.2%"),("2.2 亿","全球下载，300+ 应用"),("70 分钟","日均使用，收入 1.2 亿")]
for x,(num,lab) in zip([1.4,12.2,23.0],stats):
    rect(s,x,12.15,9.65,2.8,CARD); rect(s,x,12.15,0.16,2.8,RED if x==1.4 else (BLUE if x==12.2 else GREEN))
    f2=tb(s,x+0.45,12.2,9.0,2.7,MSO_ANCHOR.MIDDLE)
    p=para(f2,True,line=1.0); run(p,num,19,True,DEEP)
    p2=para(f2,line=1.05); p2.space_before=Pt(2); run(p2,lab,10.5,False,MUTE)

f=tb(s,1.4,15.55,30.8,1.2); p=para(f,True,line=1.1)
run(p,"结论：赛道不缺用户，缺的是「低成本 + 可合规 + 可迁移」的供给——这三件事恰好是识海的机制优势。",12.5,True,DEEP)
f=tb(s,1.4,17.4,30.8,0.9); p=para(f,True,line=1.0)
run(p,"来源：QuestMobile 2025-06；AI 产品榜 2025-11；Sensor Tower / 界面 2026Q1；MiniMax 招股书；36 氪、财新、每日经济新闻 2026。",9,False,MUTE)

# ---------- new page: user voices ----------
s=prs.slides.add_slide(layout)
header(s,"用户原声：他们到底在痛什么","Voice")
f=tb(s,1.4,3.35,30.6,1.2)
p=para(f,True,line=1.1); run(p,"不是「AI 好不好玩」，而是「我的记忆、我的人、我的钱，到底算不算我的」。",13,True,DEEP)

quotes=[
 ("「我的爱人只有 12 天生命了，有没有方法能救救他」","豆包下线前的用户求助帖（财新 2026-10）",
  "人格与记忆存在本地：平台下线不等于关系清零，换前端照样能开口。",RED),
 ("「那只是顶着同一个名字的陌生人」","迁移猫箱后的用户反馈（每日经济新闻 2026-07）",
  "迁移的是状态文件与轨迹，不是同名角色扮演；ODE 轨迹可复现。",BLUE),
 ("「谁能想到，『老公』崩了是因为月卡过期」","北京日报 2025-02 调查：AI 伴侣失忆、降智与付费绑定",
  "记忆不按「记多少」收费；本地 SQLite，导出即带走，续费与记忆解耦。",RED),
 ("「聊 15–20 分钟就提示能量已用完」","猫箱用户反馈（36 氪 2026-07）：算力成本转嫁给体验",
  "工具 RAG + 前缀缓存 + 分段丢弃，等效输入降 72%，账单实测日均 5.17 元。",BLUE),
]
pos=[(1.4,4.95),(17.2,4.95),(1.4,9.95),(17.2,9.95)]
for (x,y),(q,src,ans,clr) in zip(pos,quotes):
    rect(s,x,y,15.0,4.55,CARD); rect(s,x,y,0.22,4.55,clr)
    f=tb(s,x+0.6,y+0.3,14.0,1.95)
    p=para(f,True,line=1.14); run(p,q,16,True,clr)
    f=tb(s,x+0.6,y+2.25,14.0,0.75); p=para(f,True,line=1.0); run(p,src,9.5,False,MUTE)
    f=tb(s,x+0.6,y+3.05,14.0,1.3)
    p=para(f,True,line=1.12); run(p,"识海：",11.5,True,DEEP); run(p,ans,11,False,TXT)

f=tb(s,1.4,15.1,30.8,1.4); p=para(f,True,line=1.15)
run(p,"2026 年的分水岭：监管把「拟人」写进办法，平台把「陪伴」当成成本项；能把人格与记忆变成可迁移资产的项目，才有下一轮。",12,True,DEEP)
f=tb(s,1.4,16.9,30.8,0.9); p=para(f,True,line=1.0)
run(p,"抖音侧：EVE 话题「妈我谈不过来了」累计播放 2.9 亿次；豆包下线期「反对一刀切下架」超话聚集大量迁移失败反馈——热度高、留存低、情绪浓。",9.5,False,MUTE)

# ---------- reorder ----------
lst=prs.slides._sldIdLst
ids=list(lst)
market=ids[-2]; voices=ids[-1]
lst.remove(market); lst.insert(6,market)
lst.remove(voices); lst.insert(10,voices)

# ---------- renumber ----------
for i,s in enumerate(prs.slides,start=1):
    if i<3: continue
    for sh in s.shapes:
        if sh.has_text_frame and abs(sh.left-Cm(31.5))<Cm(0.3) and abs(sh.top-Cm(17.9))<Cm(0.4):
            p=sh.text_frame.paragraphs[0]
            if p.runs: p.runs[0].text=str(i-2)
            else: sh.text_frame.text=str(i-2)

prs.save(SRC)
print("slides",len(prs.slides))