"""把 dev/plan_src/plan_v2_full.md 排成符合规范的 Word：A4、宋体 12pt、动态目录、分节页码、规范表格。

约定：
- `# 一、xxx` -> Heading 1；`## 1.1 xxx` -> Heading 2；`### 1.1.1 xxx` -> Heading 3
- `表 x-x 题名` 紧跟表格 -> 表题（Caption 置于表上）
- `![图 2-1 题名](img/x.png)` -> 图片 + 图题（Caption 置于图下）
- `|` 表格 -> Word 表格（表头重复、行不跨页）
"""

from pathlib import Path
import re

from docx import Document
from docx.enum.section import WD_SECTION
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_LINE_SPACING
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "dev" / "plan_src" / "plan_v2_full.md"
IMG_DIR = ROOT / "dev" / "plan_src"
OUT = ROOT / "docs" / "识海项目计划书-软创赛.docx"

CN_BODY = "宋体"
CN_HEAD = "黑体"
EN = "Times New Roman"


def set_font(run, cn=CN_BODY, en=EN, size=None, bold=None, color=None):
    run.font.name = en
    rpr = run._element.get_or_add_rPr()
    rfonts = rpr.find(qn("w:rFonts"))
    if rfonts is None:
        rfonts = OxmlElement("w:rFonts")
        rpr.append(rfonts)
    rfonts.set(qn("w:ascii"), en)
    rfonts.set(qn("w:hAnsi"), en)
    rfonts.set(qn("w:eastAsia"), cn)
    if size is not None:
        run.font.size = Pt(size)
    if bold is not None:
        run.font.bold = bold
    if color is not None:
        run.font.color.rgb = color


def tune_styles(doc):
    st = doc.styles["Normal"]
    st.font.name = EN
    st.font.size = Pt(12)
    rpr = st.element.get_or_add_rPr()
    rfonts = rpr.find(qn("w:rFonts"))
    if rfonts is None:
        rfonts = OxmlElement("w:rFonts")
        rpr.append(rfonts)
    rfonts.set(qn("w:eastAsia"), CN_BODY)
    pf = st.paragraph_format
    pf.line_spacing_rule = WD_LINE_SPACING.ONE_POINT_FIVE
    pf.first_line_indent = Pt(24)
    pf.space_before = Pt(0)
    pf.space_after = Pt(0)
    pf.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY

    heads = [("Heading 1", 16, 14, 6), ("Heading 2", 14, 11, 5), ("Heading 3", 12, 9, 4)]
    for name, size, before, after in heads:
        h = doc.styles[name]
        h.font.name = EN
        h.font.size = Pt(size)
        h.font.bold = True
        h.font.color.rgb = RGBColor(0, 0, 0)
        rpr = h.element.get_or_add_rPr()
        rfonts = rpr.find(qn("w:rFonts"))
        if rfonts is None:
            rfonts = OxmlElement("w:rFonts")
            rpr.append(rfonts)
        rfonts.set(qn("w:eastAsia"), CN_HEAD)
        hp = h.paragraph_format
        hp.space_before = Pt(before)
        hp.space_after = Pt(after)
        hp.first_line_indent = Pt(0)
        hp.left_indent = Pt(0)
        hp.keep_with_next = True
        hp.line_spacing_rule = WD_LINE_SPACING.SINGLE
        hp.alignment = WD_ALIGN_PARAGRAPH.LEFT

    cap = doc.styles["Caption"]
    cap.font.name = EN
    cap.font.size = Pt(10.5)
    cap.font.bold = False
    cap.font.color.rgb = RGBColor(0, 0, 0)
    rpr = cap.element.get_or_add_rPr()
    rfonts = rpr.find(qn("w:rFonts"))
    if rfonts is None:
        rfonts = OxmlElement("w:rFonts")
        rpr.append(rfonts)
    rfonts.set(qn("w:eastAsia"), CN_BODY)
    cp = cap.paragraph_format
    cp.alignment = WD_ALIGN_PARAGRAPH.CENTER
    cp.first_line_indent = Pt(0)
    cp.line_spacing_rule = WD_LINE_SPACING.SINGLE
    cp.space_before = Pt(4)
    cp.space_after = Pt(4)


def add_toc(doc):
    p = doc.add_paragraph()
    p.paragraph_format.first_line_indent = Pt(0)
    fld = OxmlElement("w:fldSimple")
    fld.set(qn("w:instr"), 'TOC \\o "1-2" \\h \\z \\u')
    r = OxmlElement("w:r")
    rpr = OxmlElement("w:rPr")
    sz = OxmlElement("w:sz")
    sz.set(qn("w:val"), "24")
    rpr.append(sz)
    r.append(rpr)
    t = OxmlElement("w:t")
    t.text = "目录将在此处生成（在 Word 中右键选择“更新域”即可显示条目）"
    r.append(t)
    fld.append(r)
    p._p.append(fld)


def add_page_field(par):
    par.alignment = WD_ALIGN_PARAGRAPH.CENTER
    par.paragraph_format.first_line_indent = Pt(0)
    run = par.add_run()
    set_font(run, size=10.5)
    f1 = OxmlElement("w:fldChar")
    f1.set(qn("w:fldCharType"), "begin")
    ins = OxmlElement("w:instrText")
    ins.set(qn("xml:space"), "preserve")
    ins.text = "PAGE"
    f2 = OxmlElement("w:fldChar")
    f2.set(qn("w:fldCharType"), "end")
    run._r.append(f1)
    run._r.append(ins)
    run._r.append(f2)


def set_pgnum_start(section, start=1):
    sect = section._sectPr
    pg = sect.find(qn("w:pgNumType"))
    if pg is None:
        pg = OxmlElement("w:pgNumType")
        sect.append(pg)
    pg.set(qn("w:start"), str(start))


def add_body_par(doc, text):
    p = doc.add_paragraph()
    parts = text.split("**")
    for i, seg in enumerate(parts):
        if not seg:
            continue
        r = p.add_run(seg.replace("$", ""))
        set_font(r, bold=(i % 2 == 1))
    return p


def add_caption(doc, text):
    p = doc.add_paragraph(style="Caption")
    r = p.add_run(text)
    set_font(r, size=10.5)
    p.paragraph_format.first_line_indent = Pt(0)
    return p


def _is_number_like(s):
    s = s.strip().replace(" ", "")
    if not s:
        return False
    return bool(re.fullmatch(r"[0-9]+(\.[0-9]+)?([%％])?([–\-~至][0-9.]+)?", s))


def add_table(doc, rows, caption=None):
    if caption:
        add_caption(doc, caption)
    ncol = max(len(r) for r in rows)
    rows = [r + [""] * (ncol - len(r)) for r in rows]
    t = doc.add_table(rows=len(rows), cols=ncol)
    t.style = "Table Grid"
    t.alignment = WD_TABLE_ALIGNMENT.CENTER
    t.autofit = True

    # 列对齐：数字列右对齐，其余左对齐（首列居中）
    body = rows[1:] if len(rows) > 1 else []
    numeric = []
    for c in range(ncol):
        vals = [r[c] for r in body if r[c].strip()]
        numeric.append(bool(vals) and sum(1 for v in vals if _is_number_like(v)) >= 0.8 * len(vals))

    for ri, row in enumerate(rows):
        tr = t.rows[ri]._tr
        trpr = tr.get_or_add_trPr()
        cant = OxmlElement("w:cantSplit")
        trpr.append(cant)
        if ri == 0:
            th = OxmlElement("w:tblHeader")
            th.set(qn("w:val"), "true")
            trpr.append(th)
        for ci, val in enumerate(row):
            cell = t.cell(ri, ci)
            cell.vertical_alignment = 1  # center
            if ri == 0:
                shade = OxmlElement("w:shd")
                shade.set(qn("w:val"), "clear")
                shade.set(qn("w:color"), "auto")
                shade.set(qn("w:fill"), "D9D9D9")
                cell._tc.get_or_add_tcPr().append(shade)
            p = cell.paragraphs[0]
            pf = p.paragraph_format
            pf.first_line_indent = Pt(0)
            pf.left_indent = Pt(0)
            pf.right_indent = Pt(0)
            pf.space_before = Pt(2)
            pf.space_after = Pt(2)
            pf.line_spacing_rule = WD_LINE_SPACING.SINGLE
            if ri == 0:
                pf.alignment = WD_ALIGN_PARAGRAPH.CENTER
            elif ci == 0:
                pf.alignment = WD_ALIGN_PARAGRAPH.CENTER
            elif numeric[ci]:
                pf.alignment = WD_ALIGN_PARAGRAPH.RIGHT
            else:
                pf.alignment = WD_ALIGN_PARAGRAPH.LEFT
            r = p.add_run(val)
            set_font(r, size=10.5, bold=(ri == 0))

    # 表后留一点空隙，避免与下文粘连
    gap = doc.add_paragraph()
    gap.paragraph_format.space_before = Pt(0)
    gap.paragraph_format.space_after = Pt(0)
    gap.paragraph_format.line_spacing = Pt(6)
    gap.paragraph_format.first_line_indent = Pt(0)
    return t


def build():
    text = SRC.read_text(encoding="utf-8")
    lines = [ln.rstrip() for ln in text.split("\n")]

    doc = Document()
    tune_styles(doc)

    sec = doc.sections[0]
    sec.page_width = Cm(21)
    sec.page_height = Cm(29.7)
    for attr in ("top_margin", "bottom_margin", "left_margin", "right_margin"):
        setattr(sec, attr, Cm(2.5))

    # ── 封面 ──
    for _ in range(3):
        doc.add_paragraph()
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.first_line_indent = Pt(0)
    r = p.add_run("识 海")
    set_font(r, cn=CN_HEAD, size=34, bold=True)

    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.first_line_indent = Pt(0)
    p.paragraph_format.space_before = Pt(10)
    r = p.add_run("一个会自己起念、也说得清为什么的陪伴型智能体")
    set_font(r, cn="楷体", size=14)

    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.first_line_indent = Pt(0)
    p.paragraph_format.space_before = Pt(4)
    r = p.add_run("赛题方向：AI＋健康 —— 智能穿戴与个性化生活陪伴")
    set_font(r, size=11, color=RGBColor(0x44, 0x55, 0x66))

    for _ in range(6):
        doc.add_paragraph()

    for label, value in (
        ("文档名称", "项目计划书"),
        ("版本", "V1.0"),
        ("编制日期", "2026 年 12 月"),
        ("作品形态", "手机客户端 + 桌面客户端 + 常驻服务端"),
    ):
        p = doc.add_paragraph()
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        p.paragraph_format.first_line_indent = Pt(0)
        p.paragraph_format.space_before = Pt(2)
        r = p.add_run(f"{label}：{value}")
        set_font(r, size=11.5)

    # ── 目录页（新节，不显示页码）──
    s2 = doc.add_section(WD_SECTION.NEW_PAGE)
    s2.footer.is_linked_to_previous = False
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.first_line_indent = Pt(0)
    r = p.add_run("目　录")
    set_font(r, cn=CN_HEAD, size=16, bold=True)
    add_toc(doc)

    # ── 正文（新节，页码从 1 起）──
    s3 = doc.add_section(WD_SECTION.NEW_PAGE)
    s3.footer.is_linked_to_previous = False
    set_pgnum_start(s3, 1)
    add_page_field(s3.footer.paragraphs[0])

    # 打开即提示更新域，保证目录有内容
    settings = doc.settings.element
    uf = OxmlElement("w:updateFields")
    uf.set(qn("w:val"), "true")
    settings.append(uf)

    i = 0
    first_h1 = True
    while i < len(lines):
        ln = lines[i].strip()
        if not ln:
            i += 1
            continue

        if ln.startswith("### "):
            p = doc.add_paragraph(style="Heading 3")
            set_font(p.add_run(ln[4:].replace("$", "")), cn=CN_HEAD, size=12, bold=True)
            i += 1
            continue

        if ln.startswith("## "):
            p = doc.add_paragraph(style="Heading 2")
            set_font(p.add_run(ln[3:].replace("$", "")), cn=CN_HEAD, size=14, bold=True)
            i += 1
            continue

        if ln.startswith("# "):
            if not first_h1:
                doc.add_page_break()
            first_h1 = False
            p = doc.add_paragraph(style="Heading 1")
            set_font(p.add_run(ln[2:].replace("$", "")), cn=CN_HEAD, size=16, bold=True)
            i += 1
            continue

        m = re.match(r"^!\[(.+?)\]\((.+?)\)$", ln)
        if m:
            cap, rel = m.group(1), m.group(2)
            img = (IMG_DIR / rel).resolve()
            if img.exists():
                doc.add_picture(str(img), width=Cm(15))
                doc.paragraphs[-1].alignment = WD_ALIGN_PARAGRAPH.CENTER
                doc.paragraphs[-1].paragraph_format.first_line_indent = Pt(0)
                add_caption(doc, cap)
            i += 1
            continue

        if ln.startswith("|"):
            block = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                block.append(lines[i].strip())
                i += 1
            cap = None
            if block and re.match(r"^\|\s*[-:| ]+\s*\|$", block[1] if len(block) > 1 else ""):
                block.pop(1)
            rows = []
            for row in block:
                cells = [c.strip() for c in row.strip("|").split("|")]
                rows.append(cells)
            add_table(doc, rows, cap)
            continue

        if re.match(r"^表\s+[A-Z0-9]+-?[0-9]*\s+", ln):
            # 表题：下一非空行是表格时作为 Caption
            j = i + 1
            while j < len(lines) and not lines[j].strip():
                j += 1
            if j < len(lines) and lines[j].strip().startswith("|"):
                block = []
                k = j
                while k < len(lines) and lines[k].strip().startswith("|"):
                    block.append(lines[k].strip())
                    k += 1
                if len(block) > 1 and re.match(r"^\|\s*[-:| ]+\s*\|$", block[1]):
                    block.pop(1)
                rows = [[c.strip() for c in row.strip("|").split("|")] for row in block]
                add_table(doc, rows, ln)
                i = k
                continue
            add_body_par(doc, ln)
            i += 1
            continue

        add_body_par(doc, ln)
        i += 1

    OUT.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(OUT))
    print("saved", OUT, OUT.stat().st_size // 1024, "KB")


if __name__ == "__main__":
    build()
