# -*- coding: utf-8 -*-
"""生成《识海项目计划书》DOCX：封面 + 动态目录 + 三章正文 + 三个附录（自述式，不依赖其他文档页码）。"""

from pathlib import Path

from docx import Document
from docx.enum.section import WD_SECTION
from docx.enum.style import WD_STYLE_TYPE
from docx.enum.table import WD_TABLE_ALIGNMENT, WD_ALIGN_VERTICAL
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.opc.constants import RELATIONSHIP_TYPE as RT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

OUT = Path(r'E:\Users\zjx\Desktop\deepseek接QQ小号\core\识海_项目计划书.docx')

doc = Document()


def set_style_font(style, cn, size, bold=False):
    style.font.name = 'Times New Roman'
    style.font.size = Pt(size)
    style.font.bold = bold
    style.font.color.rgb = RGBColor(0, 0, 0)
    rpr = style.element.get_or_add_rPr()
    rfonts = rpr.find(qn('w:rFonts'))
    if rfonts is None:
        rfonts = OxmlElement('w:rFonts')
        rpr.append(rfonts)
    rfonts.set(qn('w:eastAsia'), cn)
    rfonts.set(qn('w:ascii'), 'Times New Roman')
    rfonts.set(qn('w:hAnsi'), 'Times New Roman')
    color = rpr.find(qn('w:color'))
    if color is not None:
        for attr in ('themeColor', 'themeShade', 'themeTint'):
            if color.get(qn('w:' + attr)) is not None:
                del color.attrib[qn('w:' + attr)]


def fmt_run(run, cn='宋体', size=10.5, bold=False):
    run.font.name = 'Times New Roman'
    run.font.size = Pt(size)
    run.bold = bold
    rpr = run._element.get_or_add_rPr()
    rfonts = rpr.find(qn('w:rFonts'))
    if rfonts is None:
        rfonts = OxmlElement('w:rFonts')
        rpr.insert(0, rfonts)
    rfonts.set(qn('w:eastAsia'), cn)
    rfonts.set(qn('w:ascii'), 'Times New Roman')
    rfonts.set(qn('w:hAnsi'), 'Times New Roman')


normal = doc.styles['Normal']
set_style_font(normal, '宋体', 12)
normal.paragraph_format.line_spacing = 1.5
normal.paragraph_format.space_before = Pt(0)
normal.paragraph_format.space_after = Pt(0)
normal.paragraph_format.first_line_indent = Pt(24)
normal.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY

title = doc.styles['Title']
set_style_font(title, '黑体', 18, bold=True)
title.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.CENTER
title.paragraph_format.space_after = Pt(18)
title.paragraph_format.first_line_indent = Pt(0)
pPr = title.element.find(qn('w:pPr'))
if pPr is not None:
    border = pPr.find(qn('w:pBdr'))
    if border is not None:
        pPr.remove(border)

subtitle = doc.styles['Subtitle']
set_style_font(subtitle, '楷体', 12)
subtitle.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.CENTER
subtitle.paragraph_format.space_after = Pt(12)
subtitle.paragraph_format.first_line_indent = Pt(0)

for name, size, before, after in (('Heading 1', 16, 14, 6), ('Heading 2', 14, 11, 5), ('Heading 3', 12, 9, 4)):
    st = doc.styles[name]
    set_style_font(st, '黑体', size, bold=True)
    st.paragraph_format.space_before = Pt(before)
    st.paragraph_format.space_after = Pt(after)
    st.paragraph_format.first_line_indent = Pt(0)
    st.paragraph_format.line_spacing = 1.5
    st.paragraph_format.keep_with_next = True

caption_style = doc.styles['Caption']
set_style_font(caption_style, '宋体', 10.5)
caption_style.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.CENTER
caption_style.paragraph_format.first_line_indent = Pt(0)
caption_style.paragraph_format.space_before = Pt(4)
caption_style.paragraph_format.space_after = Pt(4)

table_text = doc.styles.add_style('Table Text', WD_STYLE_TYPE.PARAGRAPH)
set_style_font(table_text, '宋体', 10.5)
table_text.paragraph_format.first_line_indent = Pt(0)
table_text.paragraph_format.space_before = Pt(0)
table_text.paragraph_format.space_after = Pt(0)
table_text.paragraph_format.line_spacing = 1.0

sec = doc.sections[0]
sec.page_width = Cm(21)
sec.page_height = Cm(29.7)
for attr in ('top_margin', 'bottom_margin', 'left_margin', 'right_margin'):
    setattr(sec, attr, Cm(2.5))


def p(text='', style='Normal', indent=True, align=None, bold=False, size=None, cn=None):
    par = doc.add_paragraph(style=style)
    run = par.add_run(text)
    if cn or size or bold:
        run.font.name = 'Times New Roman'
        if size:
            run.font.size = Pt(size)
        if bold:
            run.bold = True
        rpr = run._element.get_or_add_rPr()
        rfonts = rpr.find(qn('w:rFonts'))
        if rfonts is None:
            rfonts = OxmlElement('w:rFonts')
            rpr.append(rfonts)
        rfonts.set(qn('w:eastAsia'), cn or '宋体')
    if not indent:
        par.paragraph_format.first_line_indent = Pt(0)
    if align is not None:
        par.paragraph_format.alignment = align
    return par


def add_link(par, url, text):
    r_id = par.part.relate_to(url, RT.HYPERLINK, is_external=True)
    hl = OxmlElement('w:hyperlink')
    hl.set(qn('r:id'), r_id)
    run = OxmlElement('w:r')
    rpr = OxmlElement('w:rPr')
    rfonts = OxmlElement('w:rFonts')
    rfonts.set(qn('w:eastAsia'), '宋体')
    rfonts.set(qn('w:ascii'), 'Times New Roman')
    rfonts.set(qn('w:hAnsi'), 'Times New Roman')
    rpr.append(rfonts)
    color = OxmlElement('w:color')
    color.set(qn('w:val'), '000000')
    rpr.append(color)
    sz = OxmlElement('w:sz')
    sz.set(qn('w:val'), '24')
    rpr.append(sz)
    underline = OxmlElement('w:u')
    underline.set(qn('w:val'), 'single')
    rpr.append(underline)
    run.append(rpr)
    t = OxmlElement('w:t')
    t.text = text
    run.append(t)
    hl.append(run)
    par._p.append(hl)


def h1(text, new_page=False):
    par = doc.add_heading(text, level=1)
    if new_page:
        par.paragraph_format.page_break_before = True
    return par


def h2(text):
    return doc.add_heading(text, level=2)


def h3(text):
    return doc.add_heading(text, level=3)


def shade(cell, color):
    tcpr = cell._tc.get_or_add_tcPr()
    shd = OxmlElement('w:shd')
    shd.set(qn('w:val'), 'clear')
    shd.set(qn('w:fill'), color)
    tcpr.append(shd)


def add_table(caption, headers, rows, widths, numeric=()):
    cap = doc.add_paragraph(caption, style='Caption')
    cap.paragraph_format.keep_with_next = True
    table = doc.add_table(rows=1, cols=len(headers))
    table.style = 'Table Grid'
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    table.autofit = False
    hdr = table.rows[0]
    trpr = hdr._tr.get_or_add_trPr()
    th = OxmlElement('w:tblHeader')
    th.set(qn('w:val'), 'true')
    trpr.append(th)
    for i, head in enumerate(headers):
        cell = hdr.cells[i]
        cell.width = Cm(widths[i])
        cell.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
        par = cell.paragraphs[0]
        par.style = doc.styles['Table Text']
        par.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.CENTER
        run = par.add_run(head)
        fmt_run(run, size=10.5, bold=True)
        shade(cell, 'F2F2F2')
    for row in rows:
        tr = table.add_row()
        trpr = tr._tr.get_or_add_trPr()
        cant = OxmlElement('w:cantSplit')
        cant.set(qn('w:val'), 'true')
        trpr.append(cant)
        for i, value in enumerate(row):
            cell = tr.cells[i]
            cell.width = Cm(widths[i])
            cell.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
            par = cell.paragraphs[0]
            par.style = doc.styles['Table Text']
            if i in numeric:
                par.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.RIGHT
            elif i == 0:
                par.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.CENTER
            else:
                par.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.LEFT
            run = par.add_run(str(value))
            fmt_run(run, size=10.5)
    return table


def add_field(par, instr, placeholder=''):
    run = par.add_run()
    fld_begin = OxmlElement('w:fldChar')
    fld_begin.set(qn('w:fldCharType'), 'begin')
    instr_el = OxmlElement('w:instrText')
    instr_el.set(qn('xml:space'), 'preserve')
    instr_el.text = instr
    fld_sep = OxmlElement('w:fldChar')
    fld_sep.set(qn('w:fldCharType'), 'separate')
    text_el = OxmlElement('w:t')
    text_el.text = placeholder
    fld_end = OxmlElement('w:fldChar')
    fld_end.set(qn('w:fldCharType'), 'end')
    run._r.append(fld_begin)
    run._r.append(instr_el)
    run._r.append(fld_sep)
    run._r.append(text_el)
    run._r.append(fld_end)


# ---------------- 封面 ----------------
p('识海', style='Title')
p('长期陪伴智能体项目计划书', style='Subtitle')
p('动力学内核、记忆层与生活任务层的工程实现', indent=False, align=WD_ALIGN_PARAGRAPH.CENTER, size=12, cn='楷体')
p('编制单位：识海项目组', indent=False, align=WD_ALIGN_PARAGRAPH.CENTER, cn='楷体')
p('专业方向：软件学院·智能无人系统技术', indent=False, align=WD_ALIGN_PARAGRAPH.CENTER, cn='楷体')
p('版本：2026 年 11 月修订版', indent=False, align=WD_ALIGN_PARAGRAPH.CENTER, cn='楷体')
p('核验基准日：2026 年 11 月 20 日', indent=False, align=WD_ALIGN_PARAGRAPH.CENTER, cn='楷体')

# ---------------- 目录（第 2 节） ----------------
toc_section = doc.add_section(WD_SECTION.NEW_PAGE)
toc_section.top_margin = Cm(2.5)
toc_section.bottom_margin = Cm(2.5)
toc_section.left_margin = Cm(2.5)
toc_section.right_margin = Cm(2.5)
p('目　录', indent=False, align=WD_ALIGN_PARAGRAPH.CENTER, bold=True, size=16, cn='黑体')
toc_par = doc.add_paragraph(style='Normal')
toc_par.paragraph_format.first_line_indent = Pt(0)
add_field(toc_par, 'TOC \\o "1-2" \\h \\z \\u', '目录域：打开文档后按 F9 或允许更新域即可生成')

# ---------------- 正文（第 3 节） ----------------
body = doc.add_section(WD_SECTION.NEW_PAGE)
body.top_margin = Cm(2.5)
body.bottom_margin = Cm(2.5)
body.left_margin = Cm(2.5)
body.right_margin = Cm(2.5)

pg = OxmlElement('w:pgNumType')
pg.set(qn('w:start'), '1')
body._sectPr.append(pg)

for s in (doc.sections[0], toc_section):
    s.footer.is_linked_to_previous = False
    for par in s.footer.paragraphs:
        par.text = ''
body.footer.is_linked_to_previous = False
foot = body.footer.paragraphs[0]
foot.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.CENTER
foot.paragraph_format.first_line_indent = Pt(0)
add_field(foot, 'PAGE', '1')

settings = doc.settings.element
uf = OxmlElement('w:updateFields')
uf.set(qn('w:val'), 'true')
settings.append(uf)

# ================= 一、项目概述 =================
h1('一、项目概述')

p('识海是一套面向 QQ 私聊与群聊场景的长期陪伴智能体。它把“什么时候开口、为什么是这件事”做成确定性计算，把“具体怎么说”交给大模型，把“事情办到哪一步”交给生活任务状态机；三者共用同一份状态快照，记为 z(t)=[e(t),a(v,t),θ(t),ψ,u(t),g(t)]，其中 e 为情绪场，a 为记忆图谱上的激活度，θ 为门控参数，ψ 为人格向量，u 为念头值，g 为目标。项目定位为“第二十届全国大学生软件创新大赛——面向移动终端的系统级智能体验”参赛作品。文中使用“数字生命助手”一词时，仅指系统具备生命性的结构特征，不含主观意识或生物学生命的主张。')

p('本文是一份自述式文件，不依赖其他材料的页码即可完整阅读。所有事实按三档标注：已实测，指有运行数据或测试输出并注明采集时点；已实现，指代码存在且能指到文件与行号，但尚无线上统计；规划中，指设计、待建或仅有方案描述，不得读作现状。凡属判断而非读数的内容，正文直接写明“属判断”，不与实测混排。')

p('证据一律落在可直接打开的位置：政策给原文链接与文号，实现给文件与行号，数据给文件路径与统计脚本，读数给采集时点与复现命令。四类锚点分别对应“能否查条文”“能否看代码”“能否点开数据”“能否重跑出同一个数”，不靠引用他人叙述转述事实。')

add_table(
    '表 1-1　证据类型与核验方式',
    ['证据类型', '本文用到的地方', '核验方式'],
    [
        ['政策原文', '第（一）节第 4 项的四项政策事实', '打开 gov.cn 与 cac.gov.cn 原文链接核对文号、条号、施行日'],
        ['代码实现', '技术方案的各参数与判定逻辑', '在仓库打开所标文件，按行号定位；行号随版本变化，核对时以提交 f926988 为准'],
        ['运行数据', '记忆规模、事实库、逐字归档等计数', '只读运行 tools/_verify_plan.py，输出即表 3-1 的读数'],
        ['账单与用量日志', '成本三口径、缓存命中与输入规模', '按笔勾稽账单；按日汇总 usage 日志'],
        ['仿真读数', '数值稳定性与故障率', '运行 sim/shihai_sim.py --seed 20261110，读 metrics.json'],
    ],
    widths=[3.4, 6.6, 6.0],
)

h2('（一）项目背景')

h3('1. 使用周期一拉长，两类缺口同时出现')
p('当下的陪伴型产品大多停在“单点问答”：用户说一句，模型答一句，答完即散。把使用周期拉长到几个月，这套结构会同时暴露两类缺口：一类在技术上无法表示，例如没有持续状态、没有记忆存留期、没有关系强度；一类在体验上被用户直接感知，例如失忆、人设漂移、收费突兀。前一类是模型结构问题，后一类是工程结构问题，两者不能靠换一个更大的模型解决。')
p('需求规模有公开读数支撑：2025 年 6 月，AI 社交互动类应用月活为 7187 万，2025 年 8 月环比下滑 0.2%，头部产品月活落在 100 万至 500 万区间，复合增长率为负 12%（QuestMobile 数据，经财新 2025 年 10 月 18 日报道转引）。这组数字说明需求存在，但留存与付费没有跟着规模走；它属于赛道读数，不代表本项目的用户量。')

h3('2. 供给侧的四个失效')
p('社区反馈集中在四件事，且都落在工程与治理，而不是模型能力：记忆是“伪连续”，窗口一截断就失忆；人格存在提示词里，换一段提示词就换一个人；成本随对话线性上涨，免费额度与会员墙成为主要回本手段；拟人化服务已进入专项监管，而多数项目只有“能聊”的能力。')
p('这四类反馈取自 B 站、贴吧与 QQ 群的公开讨论，属定性材料，未逐条做账号级溯源；本文按“社区反馈”表述，不冒充统计结论。其中一条成本侧实测可查：同类桌宠直播 30 分钟，账面消耗 8600 余万 Token，其中 99.8% 为缓存读取，实际约 2 元。这条读数说明“账面 Token 量”与“真实成本”不是一回事，计价必须看命中结构。')

h3('3. 问题定义：三层各回答一个问题')
p('识海把问题切成三层，并规定每层只回答一个问题：动力学内核回答“为什么此刻想说”，表达层回答“这句话怎么说”，生活任务层回答“事情办到哪一步”。三层共用一份状态，但大模型只保留“怎么说”这一项职责。')
p('这一刀切分的直接后果是可解释性：每一次主动开口都能回溯到念头值、有效阈值、释放许可与由头锚点四个量；每一次记忆召回都能回溯到节点、边与复习计数；每一次提醒都能回溯到任务卡状态与回执。本章的验收指标全部围绕“能否回溯”设计。')

h3('4. 政策与市场：需求被验证，供给未被验证')
p('与本项目直接相关的政策有四件，均已核对原文（抓取日期 2026-11-20）。它们说明这条赛道的监管框架已经成形，也说明“陪伴型智能体”不再是灰色地带。')
add_table(
    '表 1-2　政策时间线',
    ['时间', '文件', '关键要求'],
    [
        ['2025-08-26', '国务院《关于深入实施“人工智能+”行动的意见》（国发〔2025〕11号）', '到 2027 年与六大重点领域广泛深度融合，新一代智能终端、智能体应用普及率超 70%；2030 年超 90%'],
        ['2025-09-01', '《人工智能生成合成内容标识办法》施行（第十四条）', '显式标识与隐式标识并用；下载、复制、导出时文件须含显式标识'],
        ['2026-04-10', '《人工智能拟人化互动服务管理暂行办法》公布（五部门令第 21 号）', '把“模拟人格+持续性情感互动”单列监管；确立包容审慎、分类分级的管理思路'],
        ['2026-07-15', '上述办法施行（第三十二条）', '拟人化互动服务成为有正式名称的业态，对服务形态提出明确要求'],
    ],
    widths=[2.4, 5.6, 7.2],
)
p('四项文件的原文链接如下，可直接核对。国务院《关于深入实施“人工智能+”行动的意见》：', indent=True)
par = doc.paragraphs[-1]
add_link(par, 'https://www.gov.cn/zhengce/content/202508/content_7037861.htm', 'https://www.gov.cn/zhengce/content/202508/content_7037861.htm')
p('《人工智能生成合成内容标识办法》：', indent=True)
par = doc.paragraphs[-1]
add_link(par, 'https://www.gov.cn/zhengce/zhengceku/202503/content_7014286.htm', 'https://www.gov.cn/zhengce/zhengceku/202503/content_7014286.htm')
p('《人工智能拟人化互动服务管理暂行办法》：', indent=True)
par = doc.paragraphs[-1]
add_link(par, 'https://www.cac.gov.cn/2026-04/10/c_1777558395078289.htm', 'https://www.cac.gov.cn/2026-04/10/c_1777558395078289.htm')
p('该办法的国务院公报刊本与答记者问：', indent=True)
par = doc.paragraphs[-1]
add_link(par, 'https://www.gov.cn/gongbao/2026/issue_12806/202606/content_7072472.html', 'https://www.gov.cn/gongbao/2026/issue_12806/202606/content_7072472.html')
p('需要说明的是，本文只做条文核对，不构成法律意见；具体适用仍应以主管部门解释与正式文本为准。')

p('需求侧的读数已经给出：亿级下载、头部产品百万级月活、日均使用超过 70 分钟。供给侧的读数同样清楚：星野与 Talkie 2025 年前九月收入约 1.2 亿元，而母公司 MiniMax 2025 年亏损超过 18 亿元；猫箱 iOS 内购累计超过 2200 万美元、连续包月 25 元；EVE 月卡 328 元。以上为媒体转引口径，本文未取得原始财报，引用时按“媒体口径”理解。')
p('把两组数放在一起，可以得到一个不依赖单家公司的判断：订阅收入覆盖不了推理成本，竞争点已从“谁会演”转向“谁算得过来、谁合得规、谁能让人把人格带走”。这正是本项目把成本单列成技术项、把确定性通道做成架构而不是运维技巧的原因。')
p('另有一组流传较广的数字，本次未找到可指向原始报告的出处，因此不进入本文论证：所谓“3 亿人愿为不孤独买单”“337 款应用”“2024 年中国市场规模 12.11 亿元”“800 万台陪伴机器人”。它们集中列在附录 A 表 A-2，待补来源后再用。')

h3('5. 本项目的位置')
p('识海不主张“更像人”，而主张“更可查”。在同一条赛道里，它选择的是白盒路线：状态可读、来源可追、回执可验、成本可对账。这条路线在监管趋严时是成本，在监管落地后是准入条件；政策把“AI 不是人”写成必须提示的义务，恰好把“可解释”从加分项变成了必答题。')

h2('（二）项目目的')

h3('1. 总目标')
p('在单机、单用户、QQ 单平台的约束下，交付一个“状态可查、来源可追、回执可验、成本可对账”的长期陪伴智能体，并让评审可以按代码位置、数据文件与复现命令核验每一条主张。多用户、多平台与手机独立端不在本期目标内，理由见第三章第（一）节第 5 项。')
p('项目同时产出三类可核验成果：一篇 95 页技术论文、一份 41 页调研汇报、一套可运行代码（73 个 Python 文件、32,279 行，不含备份目录）。三者的数字必须互相对得上；本文正文只使用能在代码、数据或账单里指到位置的事实，不使用只存在于汇报稿中的估值。')

h3('2. 五项分目标')
p('第一，状态可积分：六分量状态在给定步长下稳定，200 小时不发散。第二，记忆可衰减、可回捞：图谱激活度与记忆存留期分开衰减，原文可按需检索。第三，主动可解释：每次开口满足“越阈且许可”，并带由头锚点。第四，成本可对账：确定性通道承担大部分决策，账单可按笔勾稽。第五，边界可审计：四条不变量、六档回答策略与本地数据边界都能留下痕迹。')

h3('3. 验收指标')
p('下表把五项分目标落成可测量的指标。状态列严格区分三档：标“已实测”的，都能在附录 B 找到复现命令或数据文件；标“已实现”的，能指到代码位置；标“规划中”的，不作为本期验收依据。')
add_table(
    '表 1-3　验收指标与现状（核验日 2026-11-20）',
    ['指标', '现状值', '核验锚点', '验收方式', '状态'],
    [
        ['数值稳定', '200 h 有界、无发散；换种子逐位一致', 'sim/shihai_sim.py --seed 20261110', '重跑读 metrics.json', '已实测（仿真）'],
        ['综合故障率', '1.540 → 0.065，降幅 95.8%', 'metrics.json 的 fault_rate 三分量', '同上', '已实测（仿真，非线上）'],
        ['记忆节点规模', '2363 节点、12000 条边', 'data/plugin_data/shihai/shihai_graph.json', 'tools/_verify_plan.py 统计', '已实测'],
        ['逐字归档', '3624 行，FTS5 索引同量', 'memory_v2/transcript.db', '只读复制后 count(*)', '已实测'],
        ['守护层单测', '9 项全过', 'plugins/.../guard/tests/test_guard.py', '逐函数执行', '已实测'],
        ['归档检索单测', '13 项全过', 'tools/test_transcript_store.py', '直接运行脚本', '已实测'],
        ['关系度量自测', '63 项全过', 'sim/test_relationship_topics.py', '逐函数执行', '已实测'],
        ['工具入口', '72 个，单轮按需下发 19 个', '运行期工具清单（2026-11-20 核对）', '清点已注册工具', '已实现（静态差 3，见表 3-6）'],
        ['成本基线', '方案 A 后日均约 3.1 元；旧结构 4.2548 元', 'scripts/analyze_token_usage.py 与 tools/_token_daily.py；表 3-3', 'token 折算 + 账单对账', '已实测（重测日 2026-11-20）'],
        ['前缀缓存', '综合省 47.6%，单次 0.1041→0.0545 元', 'usage 日志 7 次对照', '只读汇总', '已实测（方案 A 前）'],
        ['输入规模', '同会话约 38k → 25k token', '[cache-diag] 按日汇总', '按日对比结构变更前后', '已实测（结构事实）'],
        ['手机端', '未打通（校园网 AP 隔离）', '短信服务 6187 端口仅本机可达', '端到端短信转发', '规划中'],
    ],
    widths=[3.0, 4.8, 4.6, 4.4, 2.2],
)

h2('（三）项目创新点')

h3('1. 把“越阈”改成“越阈且许可”')
p('常见做法是给主动发言设一个概率或一个阈值，越过就发。识海把“想说”和“可以说”拆成两个量：阈值只决定冲动够不够强，释放许可才决定现在能不能说。差别在可解释性：被拦下时能说清是被低位拦截、冲突抑制还是连续冷落抬高了门槛。边界是 ρ 固定为 0.5，属先验设定，没有做过人群标定。')

h3('2. 两套衰减并行，各管一件事')
p('图谱激活度管“此刻有多亮”，记忆存留期管“还记不记得”，两者不共用时间常数也不互相替代。常见做法是只做向量库相似度检索，结果是“召回的是碎片，不是事实”。识海用扩散激活沿边召回一串相关记忆，再用分桶保持率决定去留，这条路径在代码里可逐项核对：激活衰减在 mind/graph.py，存留期分桶在 modules/memory_v2.py。边界是三桶半衰期全部为先验设定值，没有一项来自人群测量。')

h3('3. 把隐私判据前移到注入层')
p('多数产品把“别说漏”写在提示词里，靠模型自觉。识海把判据前移到注入层：模型看到的上下文本来就不含不该被当前对象看到的事实，于是“不能泄露”成为结构约束而不是语言要求；配套六档回答策略（assure、content、confirm、deflect、mute、safe），实现在 modules/privacy_gate.py。')
p('这条创新的有效性有一个硬前提，必须与结论一起报：事实层没有 sender 字段，subject 去重为 1，involved 全为空，因此架构在真实数据上无法单独验证，正例验证留待合成数据集。截至核验日，标记为 shared 的条目已增至 170 条且全部没有对象，缺口比设计初期更大。')

h3('4. 确定性通道让成本可数')
p('把情绪更新、记忆衰减、隐私判定、关系推进、任务状态机全部做成确定性计算，只把“怎么说”和“这条有多重要”交给模型。可检验的后果有两个：行为可复现，调用次数可数。11 天 4231 笔账单可以逐笔勾稽到单一商品，正是这条设计的旁证。方案 A 上线后，同一批可数的调用在 11-13 至 11-19 的 7 个完整日上折算为日均 2.44 元，按账单同窗修正后约 3.1 元，比旧结构低约 27%，说明“可数”不只是能对账，也能随结构变化复现降本效果。')

h3('5. 四不变量与 fired 回执')
p('“说做过”必须有回执：说“我给你唱过了”之前先读 fired.json，没有对应 action 与时间戳就不说“唱过”，改说“我想给你唱”。这把语言里的行动与真实执行绑在一起，专治长期陪伴里最常见的“假装做过”。边界是四条不变量的 I2 与 I4 在方案文本与代码之间命名不同，见第二章第（四）节第 1 项。')

h3('6. 前后端同式的可观测快照')
p('门槛线不是前端估算，而是后端输出：内核快照给出 a、b、line、r_delay、rho 五个量，前端按同一式子重算并绘制。评审可以对着同一条消息，在观测台看到“为什么这条被拦下”。边界是这套观测目前只覆盖单机、单实例。')

# ================= 二、技术方案 =================
h1('二、技术方案')

h2('（一）总体架构')
p('系统分四层，每层只回答一个问题，层间通过数据契约连接而不是互相调用。这样做的目的是让“为什么”与“怎么说”在代码里也分开，避免一句提示词同时承担动机与表达。四层的职责、输入输出与代码落点如下表。')
add_table(
    '表 2-1　四层职责与落点',
    ['层次', '回答的问题', '主要输入', '主要输出', '代码落点'],
    [
        ['动力学内核', '为什么此刻、为什么是这件事', 'e、a、θ、ψ、u、g', '念头值、有效阈值、释放许可、由头', 'plugins/astrbot_plugin_shihai/mind/'],
        ['表达层', '这句话怎么说', '意图包、人格渲染参数', '语片、语音、图片', 'plugins/astrbot_plugin_shihai_behavior/behavior/'],
        ['生活任务层', '事情办到哪一步', '短信、课表、任务卡', '提醒、回执、归档', 'modules/toolbox.py、tasks 相关工具'],
        ['守护与观测', '说的与做的对不对得上', '提示词、输出、fired 回执', '拦截、降级、审计日志、状态快照', 'plugins/astrbot_plugin_shihai_guard/、front_end/serve.py'],
    ],
    widths=[2.8, 4.2, 3.4, 3.6, 5.0],
)

p('一次消息进入系统的走向是固定的：适配器收到消息后先做会话隔离与来源判定，再由记忆层组装上下文（图谱召回、事实筛选、逐字检索按需触发），内核推进状态并给出念头值、有效阈值与释放许可，表达层按意图包生成语片，守护层在生成前后各审一次，最后才落到消息出口。整条链上，模型只在“生成语片”与“判断这条记忆有多重要”两处被调用，其余环节是可复现的数值计算。')
p('动作与工具的规模按口径列出，便于核对而非笼统称“很多”：12 条前台行为、1 条后台整合动作 dream_consolidate、72 个工具；单轮实际下发的工具为 19 个（36 个静态核心命中即挂，加检索与同族展开封顶），工具总入口 85 个。这几个数字在静态扫描与运行期清单之间差 3，差额未定位，已在表 3-6 标注。')

h2('（二）功能概述')
p('功能按用户可感知的行为划分，而不是按代码目录划分。下表给出八类功能、对应的可见行为与当前状态；状态判定标准与前文一致，凡标“已实现”的都能指到代码，凡标“已实测”的都有运行读数。')
add_table(
    '表 2-2　功能模块、可见行为与实现状态（核验日 2026-11-20）',
    ['功能模块', '用户可见行为', '实现状态', '核验锚点'],
    [
        ['对话与表达', '按情绪强度与时间压力选择轻量搭话、明确提醒或分享；抢话有本地判据', '已实现', 'behavior/actions.py 顶部形态表'],
        ['记忆召回', '沿图谱边扩散激活召回相关记忆，按激活度与重要度排序后注入', '已实现', 'mind/graph.py、memory_v2.py'],
        ['记忆存留', '事实 15 天、事件 30 天、核心 90 天分桶；3、7、15 天体检日归档，只移不删', '已实现 + 已实测', 'memory_v2.py L43–54、L106–110'],
        ['逐字回捞', '原话落本地 SQLite，按需检索回原文；不占固定前缀', '已实现 + 已实测', 'transcript_store.py L47、L227–256；库内 3624 行'],
        ['人格与关系', '五维人格调情绪弛豫、念头累积、关系建立、检索宽度与抑制下限；关系按人维护、30 天半衰期', '已实现', 'mind/state.py L34–35、mind/relationship.py'],
        ['主动发言', '越阈且许可才开口，开口带由头锚点与 fired 回执', '已实现', 'mind/engine.py L280–290、L801–811'],
        ['生活任务', '短信中的快递转为任务卡，走发现、确认、排期、提醒、回执、归档六状态', '已实现 + 已实测（冒烟）', 'modules/toolbox.py；日志确认 5 个 task_* 工具注册'],
        ['观测台', '网页端查看状态快照、门槛线与控制开关', '已实现（单机单实例）', 'front_end/serve.py L1235、L1404'],
    ],
    widths=[2.8, 7.4, 3.2, 5.2],
)
p('有三处功能必须单独说明其边界，否则容易被读成“已完成”。其一，群聊场景技术可用但效果未验证：真实数据里群聊仅占 2.4%，召回率接近零，一个陪伴型智能体在群聊里基本处于失忆状态。其二，手机端未打通，短信链路止于校园网 AP 隔离。其三，法规要求的身份提示、连续使用 2 小时提醒、未成年人模式与极端情绪引导四项功能，当前代码中均未实现（核验日 2026-11-20，全仓检索无命中），状态见表 3-2。')

h2('（三）关键技术')

h3('1. 动力学内核与“越阈且许可”')
p('内核由六个分量耦合：情绪场 e、图谱激活 a、门控参数 θ、人格 ψ、念头 u、目标 g。情绪按微分方程推进，图谱沿 Hebbian 边扩散，念头按累积速率上升，自我调节决定“能不能说”。情绪场的更新形式是一个带弛豫与扰动的常微分方程，弛豫时间由人格的神经质维度调制；图谱扩散按边权与共现次数加权，避免强边无限累积。')
p('主动开口的判定不是“越阈即发”，而是“越阈且许可”：u 大于有效阈值，且释放许可 r_release 大于 ρ。有效阈值本身会被延迟项抬高：FIRE ← FIRE + δ·r_delay，同时设有硬上限，保证阈值永远顶不到念头天花板。这段逻辑在代码中可直接核对：开火判定位于 mind/engine.py 第 280 至 290 行，快照输出位于第 801 至 811 行。')
p('关键参数与代码默认值如下：开口阈值 2.10（mind/state.py 第 28 行）、念头上限 3.0（engine.py 第 68 行）、释放阈值 ρ=0.5（mind/ego.py 第 45 行）、阈值硬化上限 3.5（engine.py 第 82 行）、冷落抬升步长 0.2（engine.py 第 69 行）、延迟折算系数 δ 默认 1.0（engine.py 第 147 行）。δ 与 r_delay 是两个量，不可混读：r_delay 在冲突或连续冷落达到 2 次时取 0.15（engine.py 第 332 至 334 行），它乘在 δ 上才抬高阈值。')
p('释放许可按优先级分段：u 顶到上限直接放行；u 低于低位拦截线直接拦下；冲突、强负反馈、连续冷落进入抑制档；其余放行。抑制档的连续值恒不高于 ρ，因此“落入抑制档必然不发送”是结构保证，而不是概率保证（mind/ego.py 第 7 至 15 行）。')

h3('2. 记忆的两套衰减与复习两闸')
p('记忆层有两套“忘记”，物理含义不同，不能共用一个常数。第一套是图谱节点激活度 a(v,t)，衡量“此刻这条记忆有多亮”，按情绪调制衰减：λv(e)=λ_type/(1+α·e_dom·E_v)，其中 λ_type 对事实取 0.1、情绪 0.01、事件 0.05、高光 0.005，α=3.0。第二套是记忆库条目的存留期，按艾宾浩斯保持率分桶：事实 15 天、事件 30 天、核心 90 天，稳定度由重要度自评、情绪峰值与跨天复习次数三因子相乘得到。两套机制的代码落点分别是 mind/graph.py 与 modules/memory_v2.py 第 43 至 54 行；后者把三个半衰期换算成小时级衰减率，约为 1.93×10⁻³、9.63×10⁻⁴、3.21×10⁻⁴ 每小时。')
p('两套衰减不能混说。按激活度口径，愤怒这类高唤醒情绪的“凉下来”是小时级；按存留期口径，“还记不记得这件事”是天级。前者决定“现在想起什么”，后者决定“还留不留着”，混在一起会得出错误的遗忘曲线——这也是同类产品常被诟病的“说记得却说不清”的成因。')
p('事实层的稳定性函数还留有一处未统一的实现：代码里的 stability() 省略了情绪调制项 (1+α_E·E_v)，只保留 (1+2imp)(1+1.5n)。若按事件层的形式计算，同一批条目会得到 63 天的存留期，与实测不符。本文按代码实际行为描述，不按公式描述，这处差异列入 P1 阶段统一。')
p('复习设两道闸，防“永生记忆”：一次召回要计入复习，必须字面重合至少 2 个二元组，且距上次计分超过 24 小时；同一轮连问三次只算一次，单条记忆的复习计数上限为 12。实测也照实写：连问 3 次，recalls 只从 0 涨到 1。归档只在 3、7、15 天三个体检日发生，每天最多扫一次，且只从可注入池移到归档文件，原文一字不改。实测结论同样照实：温和档半衰期下，3 天与 7 天两档几乎不触发，真正起作用的是 15 天硬淘汰；400 条混合库推进 30 天，3 天档与 7 天档命中为 0，15 天档命中 192 条。')

h3('3. 人格调制与关系度量')
p('五维人格全部接入方程，但每一维只挂一个可观测目标：神经质 N 调情绪弛豫时间，外向性 E 调念头累积速率（倍增项 0.5+0.5E），宜人性 A 调关系建立速度，开放性 O 调记忆检索宽度（0.6 至 1.6 倍），尽责性 C 调抑制档下限（上限为 ρ−0.01）。这条纪律比“接了几维”更重要：先有可观测目标，再写调制项，避免为凑齐五维而虚构通道。')
p('三处边界必须写明。其一，O 与 C 是后期接入的，早期版本写的是“保留不启用”；C 高于 0.45 时被 ρ 截断而饱和，因此只主张“低尽责更随意”，不主张双向对称。其二，交互次数不足 20 次时该维度权重置 0，避免用几轮对话推断人格。其三，ψ 当前不随交互更新：默认值是一组硬编码初值（O 0.55、C 0.45、E 0.60、A 0.70、N 0.35，见 mind/state.py 第 34 至 35 行），启动时可被配置覆盖一次，此后运行期内不再变化，代码中没有更新路径；早期设计中“人格会随长期交互成长”的说法已撤回。')
p('关系强度按社会渗透理论分解为广度与深度：广度取近期讨论过的话题类别数，深度取自述的私密事实条数，两者乘积决定关系上限，宜人性调制建立速度，30 天半衰期衰减，并按人分开维护。这里有一个容易读错的地方：关系强度能按人分开算，但记忆内容仍会串人，因为事实层没有 sender 字段。')

h3('4. 隐私判据前移与六档策略')
p('隐私判据落在注入环节，而不是生成环节：组装上下文时先判断“这条事实该不该被当前对象看到”，不该看到的根本不进上下文；配套六档回答策略 assure、content、confirm、deflect、mute、safe，按来源与敏感度选择回应的开放程度。实现位置在 modules/privacy_gate.py：档位定义在第 18 行与第 240 行，判定入口在第 263 行，是否本人发送的判定在第 114 行。')
p('这套设计目前只验证了机制，没有验证效果，原因在数据：事实层 owner 与 subject 去重后均为 1，involved 全为空，作用域为 private 463、shared 170，且 170 条 shared 全部没有对象，即“有标记、无对象”。因此本文只表述为“记忆均 private，作用域层即过滤”，不写“门控阻断率 100%”——后者在真实数据上不成立。')

h3('5. 确定性通道与成本可数')
p('把情绪更新、记忆衰减、隐私判定、关系推进、任务状态机全部做成确定性计算，只把“怎么说”和“这条有多重要”交给模型，带来的第一个可检验后果是账单可对账：2026-11-01 07:58:45 至 11-11 15:19:58 共 4231 笔、56.8588 元，余额勾稽为 300−56.8588=243.1412；其中 11-01 单日 1760 笔、14.3106 元，占总额 25.2%，属接入当天的导入与批量实验日。')
p('剔除首日后，旧结构 10 个日界合计 42.5482 元，日均 4.2548 元，中位 4.5971 元，单笔均价 0.0172 元。这个日均已于 2026-11-20 用运行日志重测：scripts/analyze_token_usage.py 按 [cache-diag] 的真实 token 折算，方案 A（11-12 晚上线逐字归档与按需取回）之后的 7 个完整日合计 17.0462 元、日均 2.4352 元；同窗账单对账显示账单比折算高 26.0%，上修后为 3.07 元/天，与余额差 3.143 元/天互相印证，取 3.1 元，月化约 92 元，较旧结构降约 27%。现行成本以 3.1 元为准，4.2548 元只作为旧结构的对照。')
p('第二个后果是每轮输入与命中率可逐轮统计。scripts/analyze_cache_diag.py 读 [cache-diag] 的 ctxh 与 ctxprev 两个指纹，把轮次分成“前缀未变”与“前缀已变”两组，全量 763 轮的结果是：前缀未变 343 轮、输入均值 18,878 token、命中率 46.8%；前缀已变 420 轮、输入均值 10,601 token、命中率 25.7%。两组差 21 个百分点，说明命中率的主因是前缀断裂，与重启次数无关。低命中轮里只剩 1024 至 2048 token 被命中，那是 system prompt 加工具 schema 的固定前缀，历史一个字都没吃到。另有旧格式 205 条只能整体统计，无法判断前缀是否断裂。')

h2('（四）其他技术')

h3('1. 一致性守护层')
p('长期运行最容易出四类故障：时序错乱、记忆错配、人格漂移、行动失忆。守护层把它们做成四条不变量，在生成前审计、生成后校验，违规只降级不中断：注入失败也只记一条警告，不阻断对话（plugins/astrbot_plugin_shihai_guard/main.py 第 101 行注入、第 161 行校验；降级只改写措辞，不改变事实）。')
p('这里必须记录一处尚未对齐的地方。方案表述把四条不变量定义为“I1 时序、I2 来源、I3 表达归界、I4 行动记忆”，而代码 guard/invariants.py 第 4 至 7 行的定义是“时序单调、通道隔离、表达归界、解释权唯一”。两组定义在 I2 与 I4 上不同，说明“四不变量已与方案逐条对齐”这句话目前不成立。本期不修改任何一侧，只如实标注，并把统一命名列入 P1 阶段任务。')
p('守护层的验证是可复现的：test_guard.py 的 9 个用例覆盖已完成事项误判、引语隔离、人格断言越界、时序标签边界、表达强度超限、时间词检测与解释权仲裁，逐函数执行 9 项全过（见附录 B）。')

h3('2. 生活任务层')
p('任务层把短信里的快递做成可追踪的任务卡，走“发现—确认—排期—提醒—回执—归档”六个状态，不进入念头阈值。理由是硬约束不该被情绪概率拖延：“驿站 18:00 关门”不是“今天心情好不好”能决定的事。')
p('落地证据分两级：冒烟测试用临时目录与伪造短信，按五个环节断言（短信到唯一任务、重复短信不建第二条、确认后状态为 planned 且理由含下课与步行时间、到点提醒命中当前语气、已取后归档不再提醒），全部通过；真实进程侧，重启后日志确认任务层启动、5 个 task_* 工具注册成功、短信服务在 6187 端口，并真实摄入过一条短信记录。')
p('边界同样明确：所谓“顺路”目前用固定步行时间与关门时间，没有接入真实地图路况；课表是配置项，不是自动同步。')

h3('3. 可观测与前端')
p('前端观测台不是装饰。serve.py 提供 /api/state 与 /api/control 两个接口（第 1235 与 1404 行），状态快照由内核 snapshot() 生成（第 146 行调用），其中 gate 字段输出 a、b、line、r_delay、rho 五个量（engine.py 第 801 至 811 行）。观测台按同一组公式重算门槛线，因此“前端画的线”和“后端判定的线”是同一个式子，不是两套近似（前端实现见 front_end/识海心智观测台.html 的 gatePass 与 renderGate）。')

h3('4. 仿真与数值验证')
p('数值结论来自仿真，不是线上用户实验，这一点在引用时必须同时说明。仿真脚本 sim/shihai_sim.py 为单文件，约 1200 行；常用步长取 RK4 0.05 h，200 h 长时运行取 0.25 h；脚本内置 16 组检查（10 组单元检查 + 6 组场景检查），输出 14 项读数（编号 C01 至 C15，缺 C12）；随机种子 20261110，回归种子 20261111。')
p('主要读数：综合故障率由 1.540 降至 0.065，降幅 95.8%；其中行为类故障归零，残留的 0.065 全部为模型外残差；200 h 运行有界不发散，换种子后轨迹逐位一致。解释边界必须写明：这只证明数值自洽，不证明社会效度属实，也不能替代真实用户实验。')

h3('5. 工具检索与上下文装配')
p('72 个工具的 schema 全量约 31k 字符，直接全挂会挤占上下文，因此采用“固定核心 + 检索补足 + 同族展开”的策略：固定 6 个、检索 10 个、同族展开封顶 4 个，合计不超过 20 个；会话级维护粘滞集，避免同一会话内工具集反复抖动（modules/tool_retriever.py 第 5 行、第 36 至 38 行）。')
p('检索方案参考了 RAG-MCP（arXiv:2505.03275）与 ITR（arXiv:2602.17046）两条公开路线。这套策略有已知失败样本：2026-11-16 与 11-18 记录到“发”“再查一遍”“课表”三类召回失败，说明检索对短指令与领域词仍不稳，处置办法列入 P1 阶段。')

h3('6. 技术栈与工程治理')
p('运行环境为本地 Windows 主机，Python 3.11，AstrBot v4.14.6，OneBot v11 适配器，SQLite 本地存储；不依赖 GPU 完成主链路，语音识别与合成按需调用外部服务。选择单机而非云托管，是数据边界的一部分：聊天原文、人格提示词与密钥都不出本机。')
p('工程侧有三条硬约束：源码唯一副本在 plugins 目录，部署副本走同步脚本，避免两处各改一半；密钥与人格提示词外置为本地文件并加入忽略规则，公开仓库不含账号标识与聊天内容；数据统计一律只读，读取 transcript.db 前先复制，避免与运行中的 WAL 写锁冲突。这三条在附录 B 的执行记录中均可复核。')

# ================= 三、项目计划 =================
h1('三、项目计划')

h2('（一）可行性分析')

h3('1. 技术可行性：现有实现与读数')
p('技术可行性的判据不是“能不能跑起来”，而是“能不能被第三方复现”。下表是本次核验的原始读数，采集时点为 2026-11-20，统计脚本为 tools/_verify_plan.py；计数会随运行变化，引用时必须带日期。')
add_table(
    '表 3-1　代码与运行时数据现状',
    ['项目', '读数', '口径与说明'],
    [
        ['Python 文件', '73 个、32,279 行', 'plugins 目录，排除 _backup_ 备份；PowerShell 行计数为 28,986，口径不同，采用脚本值'],
        ['插件目录', '10 个', '含 behavior、mind、guard、sms、tools 等'],
        ['behavior 模块', '26 个 .py', 'modules 目录'],
        ['mind 文件', '11 个 .py', 'engine、ego、state、graph、urge 等'],
        ['工具装饰器', '69 处 @filter.llm_tool', '其中 49 处以字面量写死工具名；运行期清单为 72'],
        ['图谱规模', '2363 节点、12000 条边', 'fact 1336 / event 1005 / quote 17 / emotion 4 / highlight 1'],
        ['事实库', '633 条', 'memory_v2/fact.json；owner 全为 owner'],
        ['事件池', '快照 332 条、归档 193 条', 'event_snapshot.json 与 event_archive.json'],
        ['逐字归档', '3624 行', 'transcript.db，FTS5 索引同量'],
        ['记忆作用域', 'private 463 / shared 170', 'shared 全部 involved 为空，即“有标记、无对象”'],
        ['事实层 sender', '无该字段', '633 条均无 sender，采集层有、事实层没有'],
        ['兜底重要度占比', '事件 62.0%、事实 10.7%', '取值恰为 0.20 的条目占比；早期统计时点为 85%'],
    ],
    widths=[4.0, 5.0, 7.0],
)
p('这张表里有两处必须解释清楚。第一，图谱里的 fact 节点 1336 与事实库的 633 条不是同一层：前者是召回用的图节点（含从旧版迁移来的条目），后者是结构化事实条目，二者不能相加。第二，“兜底重要度占比”从早期记录的 85% 降到今天的 62%，只说明全量重打分的覆盖在变化，不能读作“质量提升”；全量重打分至今尚未执行。另需并列一条与早期核查不同的实况：上一轮核查（2026-11-13）记录 shared 为 1 条，并预判此后每条 owner 层新事实都会被自动标为 shared；该预判已经发生，shared 由 1 条增至 170 条，而 involved 仍为 0。')
p('测试侧有四项实跑结果（2026-11-20）：tools/test_transcript_store.py 13 项全过；guard/tests/test_guard.py 逐函数执行 9 项全过；sim/test_relationship_topics.py 63 项全过；scripts/token_budget/tests/test_token_governance.py 未收集到任何 test_ 用例，不判定为通过。本机未安装 pytest，因此“通过”指断言函数全部返回成功，不是某个测试框架的汇总报告。')
p('结论按三档写：内核、记忆、守护、任务层与观测台属“已实现”，其中数值稳定、库内规模、单测与归档检索属“已实测”；多用户独立心智、多平台实例、手机独立端、真实用户实验属“规划中”，不列为可行性依据。')

h3('2. 资源可行性：人力、成本与降本空间')
p('项目按五个角色分工，具体人数与投入人月由项目组按实际情况填写，本文不虚构。角色与职责如下表。')
add_table(
    '表 3-2　角色与职责',
    ['角色', '职责', '人数', '投入'],
    [
        ['项目负责人', '排期、对外沟通、验收把关', '××', '×× 人月'],
        ['内核与算法', '六分量方程、Ego、仿真与参数', '××', '×× 人月'],
        ['记忆与数据', '衰减、归档、FTS5 检索、数据核查', '××', '×× 人月'],
        ['前端与观测', '观测台、接口、手机端适配', '××', '×× 人月'],
        ['测试与数据', '单测、冒烟、计数核对、脱敏', '××', '×× 人月'],
    ],
    widths=[3.2, 7.0, 2.2, 3.0],
)
p('成本不用一个“日均”笼统表示，而按四个可勾稽的窗口分别报，每个窗口写明起止时间、笔数或调用数、以及数据来源。重测基准为 2026-11-20，数据源有三处：11-01 至 11-11 的逐笔账单、11-16 导出的最新流水、以及 scripts/analyze_token_usage.py 按真实 token 统计的运行日志。前两个给钱的侧，后一个给量的侧，两者必须互相校验。')
add_table(
    '表 3-3　运行成本四口径（重测日 2026-11-20）',
    ['窗口', '金额与日均', '说明'],
    [
        ['接入期 11-01 至 11-11', '4231 笔、56.8588 元', '含 11-01 调试日 1760 笔、14.3106 元，占总额 25.2%；11 个日界日均 5.1690 元，不可直接当日均'],
        ['剔除首日后 10 个日界', '42.5482 元、日均 4.2548', '中位 4.5971 元，单笔 0.0172 元；这是方案 A 之前的旧上下文结构'],
        ['方案 A 后 7 个完整日（11-13 至 11-19）', '17.0462 元、日均 2.4352', '按真实 token 折算（未命中输入 2.0、命中输入 0.04、输出 8.0 元/百万），属模型侧成本'],
        ['账单与 token 同窗对账（11-16 07:52 至 10:10）', '账单 0.3176 元、折算 0.2521 元', '账单比折算高 26.0%，说明 token 口径未覆盖全部请求；据此上修得实际日均约 3.07 元'],
    ],
    widths=[4.4, 4.6, 6.6],
)
p('重测结论：现行日均按三条相互独立的读数收敛在 3.1 元附近。方案 A 上线后共有三路读数：token 脚本测出模型侧日均 2.4352 元，按同窗对账系数 1.26 上修得实际日均 3.07 元，11-11 至 11-16 的余额差另给 3.143 元/天。三条读数一致，取 3.1 元；相对旧结构 4.2548 元下降约 27%，月化由 127.6 元降到约 92 元。')
p('三处技术说明。其一，11-16 的 56 笔流水与首尾余额完全闭合：首笔前余额 228.4009233 元，减去 56 笔合计 0.3176323 元，得 228.0832910 元，与末笔余额 228.0832909464 元一致。其二，token 统计覆盖 1050 次调用，其中方案 A 后的完整日按日志行首日期切分，旧版日志只带四个字段，已做兼容解析，因此 11-11 至 11-12 不再漏计。其三，1.26 的系数取自单个 2.3 小时窗口，样本只有一段，属修正系数而非结论；它说明“账单高于 token 折算”这个方向，不说明差额的具体构成。')
p('第四点必须与结论同时报：上述折算与对账只说明账单金额下降，不说明降本已经成立。scripts/analyze_cache_diag.py 的设计前提写明“金额只认账单，本脚本只输出结构指标、不折算成钱”，它同时读到 recall_transcript 在 763 轮内 0 次调用。也就是说，方案 A 省下的是“原文不再进注入”的那部分输入，而“按需取回原话”这条通路当前为空；收益与代价必须成对出现，不能只报 27%。')
p('预算建议按月 API 支出不超过 100 元测算，依据是现行日均 3.1 元乘以 30 天约 92 元，取整为上限。这是估值，不是承诺支出；会话量上升时按同一口径重新对账，不以旧结构的 4.2548 元为基数。')
p('进一步压缩成本有三条候选路径，本轮均未执行，不把设计判断写成已完成的收益。')
add_table(
    '表 3-4　降本路径的代价与状态',
    ['路径', '可影响输入占比', '代价', '状态'],
    [
        ['删历史（上下文 60→0）', '约 45.6%', '丢掉最近 60 轮原话，只剩摘要注入', '未执行'],
        ['修缓存（跨轮 40%→90%）', '约 36.5%，折算总输入约 18%', '只改截断节奏，不损失记忆', '未执行，属设计判断'],
        ['换推理通道', '单价降 12–28 倍', '需重验 tool_use、图片与缓存字段', '未执行'],
    ],
    widths=[4.6, 4.4, 6.0, 2.6],
)
p('三条路径里，只有“修缓存”在理论上能拿到删历史约八成量级的收益且不损失记忆；但当前没有干净样本可验证，因此它是判断，不是结论。')

h3('3. 风险与应对')
add_table(
    '表 3-5　主要风险与应对',
    ['风险', '触发信号', '应对', '当前状态'],
    [
        ['归属层改造迁移失败', 'fact.json 迁移后字段缺失或条数异常', '先备份再迁移，保留回滚脚本', '待启动'],
        ['原文检索不被调用', 'recall-diag 已埋点，763 轮内 0 次调用', '把取回从模型自觉改为系统触发：按关键词在归档中先检索再注入', '已实测为 0，风险已发生'],
        ['缓存命中率波动', '同会话输入骤降或命中跌到 1.8k', '按“是否改写历史”分组统计，不混算', '机制已定位'],
        ['手机端链路不通', '6187 仅本机可达', '换热点或内网穿透，不改编服务端', '未打通'],
        ['守护层误伤正常表达', '降级日志集中在正常语句', '按误报样本回看来源标签', '有 9 项单测'],
        ['成本随会话量上升', '日均超过 5 元或单笔均值抬头', '按表 3-4 三条路径择一实测，先修缓存', '有候选路径，未执行'],
    ],
    widths=[4.0, 4.6, 5.4, 3.0],
)

h3('4. 局限与边界')
p('经核查确认的六条局限如下：单用户、单平台、单机；已实现单用户范围内的会话隔离与按人记忆，但尚未实现多用户各自独立的心智实例、多平台实例与真实用户实验；仿真只覆盖数值自洽性，不覆盖社会效度；任务层的“顺路”用固定步行时间，未接入真实路况；课表是配置项，不是自动同步；全部心理学参数为先验设定值，没有一项来自人群测量或日志分位标定。')
p('另有三条来自数据实况核查，比上述更硬：群聊样本仅占 2.4%，所有关于群聊陪伴的主张在本数据上无法验证；归属层未落地，访问控制事实上等价于全库 private；泄漏率在真实数据上无法计算，因为“该共享”的正例为 0。')
p('还有两条观测实况必须写明：方案 A 之后“她记得原话”完全依赖 recall_transcript 被调用，埋点已上线，而 scripts/analyze_cache_diag.py 在 763 轮里读到 0 次调用，说明这条前提当前不成立——省下的输入是真，取回原话这条通路是空的；全量重要度重打分尚未执行，早期统计的 85% 兜底值只是历史时点读数。')
p('数据与隐私边界按“最小必要 + 不出本机”执行：密钥不入库、人格提示词外置为本地文件、聊天原文只落本地 SQLite、公开仓库不含任何账号标识与聊天内容。任务库只存本机，短信原文按 30 天或 500 条上限保留，取件码不进群聊、手机号不进任务卡。伦理约定同样保留：主动行为可暂停、可解释、可回滚；不宣称意识、不制造依赖；提醒以“减少操作”为目标。')

h3('5. 本文口径说明')
p('同一件事在不同材料里可能被算成两个数。本文不追求“看起来一致”，而是逐条写明采用哪一个、为什么，以及哪个数不能怎么读。')
add_table(
    '表 3-6　数字口径与禁止读法',
    ['事项', '本文取值', '不能这样读'],
    [
        ['成本日均', '现行 3.1 元（token 折算 2.4352 上修至 3.07）；旧结构 4.2548 元', '不能沿用 4.2548 当现行成本，也不能把 token 侧 2.4352 当实际支出，更不能用 11 天均值 5.1690 当日均'],
        ['缓存收益', '综合省 47.6%；单次 0.1041→0.0545 元', '不能把方案 A 前后的命中率混算，得出“等效输入降 72%”'],
        ['方案 A 后输入', '同会话 38,378→24,974 token', '不能换算成等效成本结论，窗口结构已变'],
        ['记忆作用域', 'private 463 / shared 170（合计 633）', '不能写“阻断率 100%”；shared 无对象，过滤发生在作用域层'],
        ['工具数量', '运行期 72、单轮下发 19、总入口 85', '静态装饰器 69 与运行期 72 差 3，差额未定位，不可互相替代'],
        ['δ 与 r_delay', 'δ 默认 1.0；r_delay 冲突或连续冷落 2 次时 0.15', '不能把 0.15 当成 δ'],
        ['图谱节点', '2363（2026-11-20）', '不能沿用 2351 等旧值，节点随运行增长，必须带日期'],
        ['兜底重要度', '事件 62.0%、事实 10.7%；早期为 85%', '不能把旧值当现状；全量重打分尚未执行'],
        ['四不变量命名', 'I1 时序、I2 来源/通道、I3 表达归界、I4 行动记忆/解释权', '不能宣称已逐条对齐，两侧定义在 I2 与 I4 上不同'],
    ],
    widths=[3.2, 7.4, 5.8],
)

h2('（二）排期规划')

h3('1. 已完成基线')
p('截至 2026-11-20，代码、论文、汇报与脱敏四件事已完成：代码在 plugins、front_end、tools、sim 四个目录内可运行；论文 95 页已重建并去除院校环境名；汇报 41 页已补齐页码与四痛到四层的映射；仓库完成密钥与人格提示词外置，私密配置已加入忽略规则。Git 本地最新提交为 f926988，远端仍停在较早提交，推送尚未完成，原因是 HTTPS 连接被重置、SSH 443 公钥未授权。')

h3('2. 阶段安排')
p('后续工作按“先补证据缺口、再扩端、最后扩规模”的顺序排，不并发推进。每一阶段的验收物都要求可复核，避免“做完了但没有读数”。')
add_table(
    '表 3-7　实施阶段与验收物',
    ['阶段', '周期', '主要任务', '验收物', '依赖与风险'],
    [
        ['P0 基线', '已完成', '内核、记忆、守护、任务层、论文与汇报', '可运行仓库、95 页论文、41 页汇报', '推送未完成'],
        ['P1 补证', '0–6 周', '事实层四元组改造、recall_transcript 改为系统触发（埋点已上线，读数 0）、全量重打分、四不变量命名统一', 'sender 入库率、recall 触发率、重打分覆盖率、统一后的不变量表', '涉及数据结构迁移，须先备份'],
        ['P2 扩端', '6–14 周', '手机端短信转发打通（热点或内网穿透）、周末短途第二场景', '端到端短信到提醒的完整链路', '校园网 AP 隔离，需换网络路径'],
        ['P3 扩规模', '14–24 周', '多用户独立心智、真实用户研究、CI', '多实例隔离测试、用户研究方案', '工作量最大，工作量与排期须按人力重估'],
    ],
    widths=[2.2, 2.6, 6.0, 4.6, 4.0],
)

h3('3. 交付物与可复现性')
p('本文独立成篇，不引用其他文档的页码；下列成果是项目产出，不作为本文的论证依据。')
add_table(
    '表 3-8　交付物清单',
    ['交付物', '形态', '完成状态'],
    [
        ['技术论文', 'PDF，95 页', '已完成'],
        ['调研汇报', 'PPTX，41 页', '已完成'],
        ['可运行代码', 'plugins、front_end、tools、sim', '已完成，待推送'],
        ['项目计划书', 'DOCX，本文', '本次交付'],
        ['证据索引', '本文附录 A 与 tools/_verify_plan.py', '本次交付'],
        ['实验操作手册与问卷', '文档', '已有底稿，需按 P1 指标更新'],
    ],
    widths=[4.6, 6.4, 5.0],
)
p('复现入口有三个：仿真脚本 sim/shihai_sim.py 单文件约 1200 行，运行 python sim/shihai_sim.py --seed 20261110 即生成 16 张检查图与 metrics.json，确定性检查换种子逐位一致；单测 tools/test_transcript_store.py 直接运行即输出 13 项结果；守护层测试逐函数执行 9 项。数据侧可用 tools/_verify_plan.py 只读统计节点、事实、事件与归档条数，不触碰真实库。')
p('后续方向取三条近期工作：手机任务卡与 PC 推理的跨端确认、周末短途旅行作为第二场景、把仿真脚本整理进仓库并补 CI；再往后是多用户独立心智、真实地图路况与更细的提醒边界。本计划书把这三件并入 P1 至 P3，不另起一套路线。')

# ================= 附录 =================
h1('附录 A　证据索引', new_page=True)
p('本附录把正文中的关键主张逐条落到可查位置。代码行号以提交 f926988 为准；行号会随代码改动漂移，核对时以函数名或常量名为主，行号为辅。')
add_table(
    '表 A-1　关键主张与证据锚点',
    ['编号', '主张', '证据锚点', '复核方式'],
    [
        ['A1', '六分量状态与三层切分', 'mind/state.py 的 state 结构；表 2-1', '读代码与表 2-1'],
        ['A2', '两套衰减与三桶半衰期', 'memory_v2.py L43–54；mind/graph.py', '读代码常量'],
        ['A3', '复习两闸与体检日', 'memory_v2.py L106–110；第（三）节第 2 项', '读代码；重跑仿真'],
        ['A4', '人格五维单目标、ψ 不更新', 'state.py L28、L34–35；engine.py L68–82', '读代码常量'],
        ['A5', '关系广度深度与 30 天半衰期', 'mind/relationship.py', '读代码'],
        ['A6', '动作 12+1、工具 72、单轮 19', '运行期工具清单；behavior/actions.py 顶部', '清点已注册工具'],
        ['A7', '成本四口径与缓存 47.6%', 'scripts/analyze_token_usage.py；scripts/analyze_cache_diag.py；tools/_token_daily.py；账单 11-01 至 11-11；表 3-3', '重跑三脚本 + 余额勾稽'],
        ['A8', '逐轮输入与命中率、recall 0 次', 'scripts/analyze_cache_diag.py 全量输出（763 轮 / 旧格式 205 条）', '重跑脚本，读【二】【三】【五】三段'],
        ['A9', '四不变量与两套命名', 'guard/invariants.py L4–7；guard/main.py L101、L161', '读代码与单测'],
        ['A10', '任务层状态机与冒烟', 'modules/toolbox.py；启动日志', '读日志'],
        ['A11', '真实数据三数字分开报', 'fact.json、event_*.json 统计；表 3-1', '运行 tools/_verify_plan.py'],
        ['A12', '手机端、多用户、参数先验等局限', '第（一）节第 5 项', '读正文'],
        ['A13', '政策文号、条号、施行日', 'gov.cn 国发〔2025〕11号；标识办法第十四条；cac.gov.cn 令第 21 号第三十二、十七、二十一条', '打开原文链接（见表 1-2 后链接）'],
        ['A14', '赛道月活 7187 万等市场读数', '财新 2025-10-18 报道转引 QuestMobile', '读报道原文'],
        ['A15', '代码与数据计数', 'tools/_verify_plan.py 输出；附录 B', '运行脚本'],
    ],
    widths=[1.4, 5.6, 6.4, 2.6],
)
add_table(
    '表 A-2　未采信数据（待补原始出处）',
    ['数据', '出现位置', '未采信理由'],
    [
        ['3 亿人愿为“不孤独”买单', '调研汇报第 2 页', '未找到可指向原始调研的出处'],
        ['337 款陪伴类应用', '调研汇报第 2 页', '与“300+ 在营、2025 新上 128 款”口径不一'],
        ['2024 年中国市场规模 12.11 亿元', '调研汇报第 2 页', '未标注统计机构与口径'],
        ['800 万台陪伴机器人', '调研汇报第 2 页', '无发布机构与年份'],
        ['日均 5.17 元', '调研汇报第 27 页', '分子分母口径不匹配，已按稳态口径自纠'],
    ],
    widths=[5.0, 4.4, 6.6],
)

h1('附录 B　核验记录', new_page=True)
p('以下记录为本次编制过程中的实际执行结果，命令与输出均可重跑。采集时点 2026-11-20，环境为本地 Windows、Python 3.11。')
add_table(
    '表 B-1　核验执行记录',
    ['项目', '命令或脚本', '结果'],
    [
        ['代码规模', 'tools/_verify_plan.py', '73 个 .py、32,279 行；behavior 26 个模块、mind 11 个文件'],
        ['图谱与事实库', '同上', '2363 节点、12000 边；fact.json 633 条；event_snapshot 332；archive 193'],
        ['逐字归档', '只读复制后 SQLite count', 'transcript 3624 行；transcript_fts 3624 行'],
        ['属性缺口', '同上', 'fact.json 无 sender 字段；involved 非空 0；shared 170'],
        ['兜底重要度', '同上', '事件池 206/332（62.0%）；事实池 68/633（10.7%）'],
        ['守护层测试', '逐函数执行 test_guard.py', '9 项全过'],
        ['归档检索测试', 'python tools/test_transcript_store.py', '13 项全过'],
        ['关系度量测试', '逐函数执行 sim/test_relationship_topics.py', '63 项全过'],
        ['政策原文', 'web 抓取 cac.gov.cn / gov.cn', '文号、条号、施行日与正文一致'],
        ['页数与页眉', 'python-pptx / pymupdf', '汇报 41 页；论文 95 页'],
    ],
    widths=[3.6, 6.0, 6.4],
)
p('两点说明。其一，测试执行采用逐函数调用而非 pytest，原因是本机 Python 环境未安装 pytest；这不改变断言内容，但“测试通过”指的是这些断言函数全部返回成功，不是某个测试框架的汇总报告。其二，静态扫到 69 处 @filter.llm_tool 装饰器，运行期清单为 72 个，差额 3 个未在本次核验中定位，已在表 3-6 标注。')

h1('附录 C　术语表', new_page=True)
add_table(
    '表 C-1　术语与含义',
    ['术语', '含义'],
    [
        ['z(t)', '六分量状态：情绪 e、图谱激活 a、门控参数 θ、人格 ψ、念头 u、目标 g'],
        ['越阈且许可', '念头超过有效阈值，且释放许可大于 ρ，两者同时成立才发送'],
        ['有效阈值', '基准阈值经冷落与延迟项抬升后的当前门槛，设有硬上限'],
        ['两套衰减', '图谱激活度的情绪调制衰减，与记忆库条目的保持率分桶衰减'],
        ['体检日', '第 3、7、15 天执行的归档检查，只移不删'],
        ['四不变量', '时序、来源或通道、表达归界、行动记忆或解释权，用于生成前后校验'],
        ['注入层判据', '在组装上下文时决定哪些事实可被当前对象看到，而非依赖模型自觉'],
        ['方案 A', '逐字归档、按需取回：原文落本地 SQLite，注入侧只放摘要'],
    ],
    widths=[4.0, 12.0],
)

doc.save(str(OUT))
print('saved', OUT, OUT.stat().st_size)
