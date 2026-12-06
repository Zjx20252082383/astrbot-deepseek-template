# -*- coding: utf-8 -*-
import os
from pptx import Presentation
from pptx.util import Cm, Pt
from pptx.dml.color import RGBColor

SRC=r"E:\Users\zjx\Desktop\deepseek接QQ小号\core\识海_深度项目调研汇报.pptx"
prs=Presentation(SRC)
BLUE=RGBColor(0x2F,0x6F,0xB0); DEEP=RGBColor(0x1F,0x4E,0x79); RED=RGBColor(0xC0,0x39,0x2B); TXT=RGBColor(0x26,0x2B,0x33)

# --- slide 4 bullet 0: drop stale extra runs ---
s=prs.slides[3]
for sh in s.shapes:
    if sh.has_text_frame and sh.text_frame.text.startswith("▪ 机会"):
        tf=sh.text_frame; p=tf.paragraphs[0]
        p.runs[0].text="▪ 机会　2025-08「人工智能+」与 2026「十五五」同向：智能经济要有温度，陪伴型智能体第一次有了正式业态名分。"
        for r in p.runs[1:]: r._r.getparent().remove(r._r)
print("p4 ok")

# --- market page: fix wraps, add 5th metric ---
s=prs.slides[6]
for sh in s.shapes:
    if not sh.has_text_frame: continue
    tf=sh.text_frame
    for p in tf.paragraphs:
        for r in p.runs:
            if "迁猫箱后记忆不等价" in r.text:
                r.text=r.text.replace("豆包、千问智能体下线，10-15 数据销毁；迁猫箱后记忆不等价","豆包、千问智能体下线，10-15 数据销毁，迁移后记忆不等价")
            if "猫箱连续包月 25 元" in r.text:
                r.text="猫箱包月 25 元、猫粮 100 粒 = 1 元；EVE 月卡 328 元，本质是 Token 预付。"
    if tf.text.startswith("7187 万"):
        p=tf.add_paragraph(); p.space_before=Pt(8); p.line_spacing=1.16
        r=p.add_run(); r.text="800 万台　"; r.font.name="微软雅黑"; r.font.size=Pt(12); r.font.bold=True; r.font.color.rgb=RED
        r2=p.add_run(); r2.text="全球陪伴机器人保有量（中研普华 2025）；功能探索完即闲置，二手转卖多。"; r2.font.name="微软雅黑"; r2.font.size=Pt(11); r2.font.color.rgb=TXT
print("p7 ok")

# --- pain page is index 9 ---
s=prs.slides[9]
m={
 (2.0,4.2):"记忆", (2.1,6.1):"记忆是「租」来的",
 (2.1,7.5):"「失忆 / 记不住 / 吞设定」是评论区高频词；记忆增强被做成月付会员，有用户累计 5000 元「买断」一段记忆。",
 (2.1,12.4):"本地记忆资产", (2.1,13.8):"三元组 + 原文锚点；SQLite 落盘，导出即带走，不按「记多少」收费",
 (12.6,4.2):"归属", (12.6,6.1):"人设说没就没",
 (12.6,7.5):"2026-07-15 豆包、千问智能体下线，10-15 数据销毁；迁到猫箱后用户说「那只是顶着同一个名字的陌生人」。",
 (12.6,12.4):"人格与记忆可搬走", (12.6,13.8):"ODE 状态 + 本地人格文件；换前端、换模型，人还是那个人",
 (23.1,4.2):"可信", (23.2,6.1):"越像人，越危险",
 (23.2,7.5):"办法禁止诱导依赖与情感操纵；未成年禁虚拟伴侣；超 2 小时须提醒；极端情绪须干预并联络紧急联系人。",
 (23.2,12.4):"守护层 + 合规开关", (23.2,13.8):"双重闸门、过载切断；时长提醒与情绪干预留痕、可审计",
}
hit=0
for sh in s.shapes:
    if not sh.has_text_frame: continue
    key=(round(sh.left/360000,1),round(sh.top/360000,1))
    if key in m:
        p=sh.text_frame.paragraphs[0]; p.runs[0].text=m[key]; hit+=1
        for r in p.runs[1:]: r._r.getparent().remove(r._r)
        for extra in sh.text_frame.paragraphs[1:]: extra._p.getparent().remove(extra._p)
    if sh.text_frame.text.startswith("痛点分析"):
        sh.text_frame.paragraphs[0].runs[0].text="痛点分析：记忆、归属、可信——三类结构性缺口"
print("pain hits",hit)

prs.save(SRC)
print("saved")