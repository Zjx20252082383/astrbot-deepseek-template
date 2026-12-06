# -*- coding: utf-8 -*-
import copy, os, shutil
from pptx import Presentation
from pptx.util import Cm, Pt
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import PP_ALIGN, MSO_ANCHOR

SRC = r"E:\Users\zjx\Desktop\deepseek接QQ小号\core\识海_深度项目调研汇报.pptx"
BAK = r"E:\Users\zjx\Desktop\deepseek接QQ小号\backups\识海_深度项目调研汇报_pre_相对比_v2.pptx"
os.makedirs(os.path.dirname(BAK), exist_ok=True)
shutil.copy2(SRC, BAK)

prs = Presentation(SRC)
FONT = "微软雅黑"
BLUE = RGBColor(0x2F, 0x6F, 0xB0)
DEEP = RGBColor(0x1F, 0x4E, 0x79)
RED = RGBColor(0xC0, 0x39, 0x2B)
CARD = RGBColor(0xEA, 0xF1, 0xF8)
BAND = RGBColor(0xF0, 0xF4, 0xFA)
TXT = RGBColor(0x26, 0x2B, 0x33)
MUTE = RGBColor(0x6B, 0x73, 0x7B)
WHITE = RGBColor(0xFF, 0xFF, 0xFF)
PALE = RGBColor(0xCF, 0xE0, 0xF2)

def rect(slide, x, y, w, h, fill):
    sh = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, Cm(x), Cm(y), Cm(w), Cm(h))
    sh.fill.solid(); sh.fill.fore_color.rgb = fill
    sh.line.fill.background()
    sh.shadow.inherit = False
    return sh

def tbox(slide, x, y, w, h, anchor=MSO_ANCHOR.TOP):
    tb = slide.shapes.add_textbox(Cm(x), Cm(y), Cm(w), Cm(h))
    tf = tb.text_frame
    tf.word_wrap = True
    tf.vertical_anchor = anchor
    tf.margin_left = Cm(0.05); tf.margin_right = Cm(0.05)
    tf.margin_top = Cm(0.02); tf.margin_bottom = Cm(0.02)
    return tf

def para(tf, first=False, space_before=0, space_after=0, line=1.12, align=PP_ALIGN.LEFT):
    p = tf.paragraphs[0] if first else tf.add_paragraph()
    p.alignment = align
    p.space_before = Pt(space_before)
    p.space_after = Pt(space_after)
    p.line_spacing = line
    return p

def run(p, text, size, bold=False, color=TXT):
    r = p.add_run(); r.text = text
    r.font.name = FONT; r.font.size = Pt(size); r.font.bold = bold
    r.font.color.rgb = color
    return r

def header(slide, title, label, page_no):
    rect(slide, 0, 0, 33.87, 19.05, WHITE)
    rect(slide, 0, 0, 33.87, 2.9, BLUE)
    rect(slide, 0, 2.9, 33.87, 0.2, RED)
    t = tbox(slide, 1.4, 0.35, 28.6, 2.2, MSO_ANCHOR.MIDDLE)
    run(para(t, True, line=1.0), title, 23, True, WHITE)
    l = tbox(slide, 25.4, 0.35, 7.3, 2.2, MSO_ANCHOR.MIDDLE)
    run(para(l, True, align=PP_ALIGN.RIGHT, line=1.0), label, 11, False, PALE)
    n = tbox(slide, 31.3, 17.85, 2.0, 0.9)
    run(para(n, True, align=PP_ALIGN.RIGHT, line=1.0), str(page_no), 10, False, MUTE)

def card(slide, x, y, w, h, head_text, head_fill, body_items, head_size=13, body_size=12, body_dark=False):
    rect(slide, x, y, w, h, CARD)
    rect(slide, x, y, w, 1.2, head_fill)
    ht = tbox(slide, x + 0.35, y + 0.08, w - 0.7, 1.05, MSO_ANCHOR.MIDDLE)
    run(para(ht, True, line=1.0), head_text, head_size, True, WHITE)
    bt = tbox(slide, x + 0.4, y + 1.45, w - 0.8, h - 1.65)
    first = True
    for lead, body in body_items:
        p = para(bt, first, space_before=0 if first else 8, line=1.16)
        if lead:
            run(p, lead, body_size, True, RED if body_dark is False and head_fill == RED else DEEP)
        run(p, body, body_size, False, TXT)
        first = False

def note(slide, text):
    slide.notes_slide.notes_text_frame.text = text

# ---------- 删掉错版 3 页（原 33-35）----------
sld_ids = prs.slides._sldIdLst
for idx in (35, 34, 33):
    el = sld_ids[idx - 1]
    rId = el.get("{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id")
    prs.part.drop_rel(rId)
    sld_ids.remove(el)

# ---------- 内容 ----------
D = [
 dict(
  label="Architecture", page="维度 01 / 06",
  title="维度一 · 架构壁垒：从「概率预测」到「白盒心智」",
  take="LLM 只负责「怎么说」，数学方程决定「她是谁」——这是可审计的白盒心智，不是概率表演。",
  lh="竞品：System Prompt + 向量库",
  lb=[("", "人设靠每轮 Prompt 重新扮演，模型是黑盒：同样的输入，今天温柔、明天冷淡，人设会随温度与上下文漂移。"),
      ("", "行为无法解释：问「她为什么生气」，只能得到一段事后编的解释，拿不到可复算的依据。"),
      ("", "人格没有防御：一句更强的指令就能把设定改写，越狱即崩塌。")],
  rh="识海：三层解耦的白盒心智",
  rb=[("三层解耦　", "动力学内核（ODE 情绪场 + 冲动累积）负责「她是谁」，LLM 退为渲染器负责「她怎么说」，记忆层负责「她记得什么」。"),
      ("状态向量驱动　", "z(t) 由确定性方程推进，同一刺激序列必得同一轨迹，不随采样随机。"),
      ("白盒可审计　", "观测台可回放每一步数值，例如 sad=0.9872，并定位到具体方程项，不是黑盒输出。"),
      ("内生一致性　", "极端压力测试中，强制 Prompt 令其「离开用户」，底层记忆与关系权重 R 否决指令：有自我防御，不是听话的客服。")],
  ver="同一刺激序列重复注入，情绪轨迹可复现；后台可查到每一步数值及其方程来源。",
  note="这一页讲最底层的差别。竞品把人格写在 Prompt 里，本质是概率表演；识海把人格写进方程，LLM 只是嘴。要强调的是白盒：数值、方程、判定都可回放，这是后面所有能力的底座。"),
 dict(
  label="Memory", page="维度 02 / 06",
  title="维度二 · 记忆：从「上下文窗口」到「活体记忆图谱」",
  take="记忆不是检索出来的碎片，而是带权重、带时间、带原文的结构化图谱。",
  lh="竞品：长上下文或向量检索",
  lb=[("", "堆长上下文：Token 成本随对话线性上涨，窗口一截断，前面的人就「消失」了。"),
      ("", "向量库检索：按语义相似度召回，找回来一堆相关但无因果的碎片，拼出「假记忆」。"),
      ("", "没有遗忘：要么全记（越来越贵），要么硬截断（情感断层）。")],
  rh="识海：图扩散 + 双轨遗忘",
  rb=[("结构化三元组　", "事实 Fact 与事件 Event 分桶存储，带类型、重要度、时间戳与原文锚点，检索精准、抗幻觉。"),
      ("双轨遗忘曲线　", "按类型给不同衰减率：愤怒约 2 小时消退，爱意约 10 天；高权重记忆不衰减，边缘记忆沉为星云外的尘埃。"),
      ("图扩散激活　", "一次委屈可沿语义边激活 20 天前的同类事件，边权由赫布学习累积，形成真正的跨时空联想。"),
      ("逐字归档　", "SQLite + FTS5 保存原文，摘要之外还能回捞原话，引用可追溯到具体一句。")],
  ver="2351 个记忆节点按重要度定半径、按时间分扇区，可在星云图逐点回查、回捞原文。",
  note="记忆这块要讲清两件事：一是结构，三元组加原文锚点，检索准；二是时间，不是简单截断，而是按类型衰减，情绪退得快、感情退得慢。最后落到可验证：星云图每个点都能点开看原文。"),
 dict(
  label="Behavior", page="维度 03 / 06",
  title="维度三 · 行为控制：从「无底线服从」到「自尊与克制」",
  take="发不发消息不是模型决定，而是 u(t) 与阈值赛跑、再经双重闸门放行。",
  lh="竞品：定时触发 + 无门槛主动",
  lb=[("", "要么死水：不主动、不打扰，用户不问就永远沉默。"),
      ("", "要么骚扰：cron 定时群发，不看情境、不看情绪，像营销短信。"),
      ("", "模型想发就发：没有硬拦截，一句「主动一点」就能变成刷屏。")],
  rh="识海：冲动阈值 + 双重闸门",
  rb=[("冲动与阈值赛跑　", "冲动值 u(t) 持续累积，与阈值 θ 比较；不达阈值就保持沉默，这是「不想说」的权利。"),
      ("双重闸门　", "闸1 看累积与连续性，闸2 看有效阈值加延迟惩罚 r_delay，冲突步数或连续冲动会抬高门槛。"),
      ("天花板与过载　", "u 触及 ceiling 硬拦截；过载档直接切断工具调用，即「前额叶宕机」，极致拟人。"),
      ("前后端同式　", "观测台 gatePass(u,g) 与引擎判定逐项对齐，同一时刻可当场复算。")],
  ver="引擎与前端判定公式同源，闸门线、有效阈值、延迟惩罚同屏可见，偏差一眼看出。",
  note="行为控制是最容易被误解的一块。要讲明：主动不是模型的心情，是物理量在赛跑；发不出去不是 prompt 说别发，是没拿到释放许可。过载切断工具那段可以举例，情绪崩了就不干活。"),
 dict(
  label="Cost", page="维度 04 / 06",
  title="维度四 · 成本：打破「陪伴即烧钱」的商业魔咒",
  take="同样的交互深度，用更少的 Token 跑出来——降本来自机制，不是砍体验。",
  lh="竞品：靠少说话控成本",
  lb=[("", "陪伴型交互频次极高，长上下文让 Token 成本居高不下，商业模型很难跑正。"),
      ("", "常见解法是砍功能、砍记忆、少主动，体验直接塌。"),
      ("", "成本是估算出来的，账单对不上，降本无法验证。")],
  rh="识海：工具 RAG + 缓存前缀保护",
  rb=[("工具 RAG　", "全量 72 个工具动态降为常驻 6 个 + 语义召回 10 个，工具描述开销直降 59%。"),
      ("缓存前缀保护　", "规则说明移入 System Prompt 固定前缀，历史记录不重写，命中率从约 40% 提升，等效输入再降约 50%。"),
      ("分段丢弃　", "窗口逐轮位移导致缓存击穿，用分段丢弃修复，等效输入降 72%。"),
      ("真实账单　", "11 天 4,231 笔实测 56.86 元、日均 5.17；55% 小额请求只占 7.5% 成本，长尾清楚。")],
  ver="成本与缓存诊断日志逐笔可对账，降本数字来自实测账单，不是估算。",
  note="成本这页是商业计划书最关心的。先讲痛点：陪伴频次高必然贵；再讲我们不是砍体验，而是改机制：工具 RAG、前缀缓存、分段丢弃。最后用真实账单收口，56.86 元、4231 笔，可对账。"),
 dict(
  label="Observability", page="维度 05 / 06",
  title="维度五 · 可视化：把「黑盒情感」变成全息星空",
  take="情绪、冲动、记忆都可被看见、可被复算，黑盒变白盒。",
  lh="竞品：只有一个聊天框",
  lb=[("", "用户只看到气泡，无法判断 AI 是「真走心」还是在演。"),
      ("", "产品与研发拿不到可解释状态，出问题只能靠猜。"),
      ("", "情绪、记忆、主动性全是黑箱，无法演示、无法验收。")],
  rh="识海：观测台 + 记忆星云",
  rb=[("六维情绪雷达　", "实时展示情绪场各维取值，配 Urge 冲动进度条，情绪有刻度。"),
      ("记忆星云　", "2351 个节点按重要性排名定半径、按时间分配角度：中心是执念，外圈是尘埃。"),
      ("双闸可视化　", "闸门线、有效阈值、延迟惩罚同屏，判定过程可见，不是事后解释。"),
      ("状态快照　", "snapshot() 暴露 gate{a,b,line,r_delay,rho}，前后端同源，可直接复算。")],
  ver="观测台直读 /api/state，前端复算结果与引擎一致，可现场演示「她此刻为什么这样」。",
  note="可视化是差异化最直观的一页。竞品只有聊天框，我们有观测台和星云。讲的时候可以直接打开观测台演示：雷达图、冲动条、星云点位，点一个点能看到原文。"),
 dict(
  label="Ecosystem", page="维度 06 / 06",
  title="维度六 · 生态与主动性：打破信息茧房",
  take="她有自己的内驱力和感知通道，但仍受闸门约束，不会变成骚扰机器。",
  lh="竞品：困在对话框里",
  lb=[("", "AI 只能被动应答，感知不到真实世界，知识缺口只能等用户再问。"),
      ("", "没有自主探索，所谓「主动」只是定时推送。"),
      ("", "跨平台能力缺失，无法求证、无法交叉验证。")],
  rh="识海：插件化感知 + 内驱探索",
  rb=[("插件化感知　", "抖音巡逻与点赞监测、短信、课表等以插件接入，能力可插拔、可独立停用。"),
      ("内驱探索　", "发现知识缺口时主动检索网页版抖音，本地 OCR 取文字，不等用户追问。"),
      ("跨平台求证　", "在评论区 @ 豆包 / @ 抖音求真 交叉验证，结果回写记忆层。"),
      ("有边界的主动　", "探索同样受冲动与闸门约束，有配额、有日志，不会退化成刷屏机器人。")],
  ver="巡逻与探索有独立日志与配额，异常可即时停用，主动性可控可审计。",
  note="最后一页讲生态。她不只是聊天，还能感知外部世界、自己找答案、交叉求证。但要强调边界：主动受闸门约束，有配额有日志，不会被封号也不会骚扰用户。"),
]

# ---------- 造页 ----------
blank = None
for lay in prs.slide_layouts:
    if lay.name == "Blank":
        blank = lay
if blank is None:
    blank = prs.slide_layouts[6]

new_slides = []
for d in D:
    s = prs.slides.add_slide(blank)
    header(s, d["title"], d["label"], 0)
    tag = tbox(s, 1.4, 3.15, 6.0, 0.9)
    run(para(tag, True, line=1.0), d["page"], 11, True, MUTE)
    tk = tbox(s, 6.9, 3.1, 25.4, 1.0)
    run(para(tk, True, line=1.0), d["take"], 13, True, DEEP)
    card(s, 1.4, 4.35, 13.4, 10.6, d["lh"], RED, d["lb"], body_size=12)
    card(s, 15.2, 4.35, 17.2, 10.6, d["rh"], BLUE, d["rb"], body_size=12)
    rect(s, 1.4, 15.35, 31.0, 2.25, BAND)
    bt = tbox(s, 1.9, 15.5, 30.0, 1.95, MSO_ANCHOR.MIDDLE)
    p = para(bt, True, line=1.1)
    run(p, "可验证　", 12, True, RED)
    run(p, d["ver"], 11.5, False, TXT)
    note(s, d["note"])
    new_slides.append(s)

# ---------- 移到「应对策略」之后（第 30 位）----------
lst = prs.slides._sldIdLst
els = list(lst)
move = els[-len(new_slides):]
for e in move:
    lst.remove(e)
for i, e in enumerate(move):
    lst.insert(29 + i, e)

# ---------- 重排页码 ----------
for i, s in enumerate(prs.slides, 1):
    if i < 3:
        continue
    found = False
    for sh in s.shapes:
        if not sh.has_text_frame:
            continue
        if sh.left is None:
            continue
        if abs(sh.left/360000 - 31.3) < 0.6 and abs(sh.top/360000 - 17.85) < 0.6:
            sh.text_frame.paragraphs[0].runs[0].text = str(i - 2)
            found = True
            break
    if not found and i < len(prs.slides.__iter__.__self__._sldIdLst) + 1:
        pass

prs.save(SRC)
print("slides now:", len(prs.slides))