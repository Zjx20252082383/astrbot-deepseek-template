# -*- coding: utf-8 -*-
import io, os, re

f = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'ch2.py')
s = io.open(f, encoding='utf-8').read()

start = s.index('def shot_grid(')
end = s.index("h('第二章  技术方案', 1)")

new = '''def shot_grid(items, cap_text):
    """每行 3 张，图与说明同格；图题用独立段落 + keep_with_next 绑定表格首行"""
    n = len(items)
    rows = (n + 2) // 3
    cp0 = doc.add_paragraph()
    cp0.alignment = A.CENTER
    cp0.paragraph_format.first_line_indent = Pt(0)
    cp0.paragraph_format.space_before = Pt(6)
    cp0.paragraph_format.space_after = Pt(3)
    cp0.paragraph_format.keep_with_next = True
    r0 = cp0.add_run(cap_text)
    r0.font.size = Pt(10.5)
    r0.font.name = 'Times New Roman'
    r0.font.bold = True
    r0.font.color.rgb = C_GREY
    r0._element.rPr.rFonts.set(qn_font(), '宋体')

    t = doc.add_table(rows=rows, cols=3)
    t.style = 'Table Grid'
    t.alignment = WD_TABLE_ALIGNMENT.CENTER
    t.autofit = False
    for i, w in enumerate([5.15, 5.15, 5.15]):
        t.columns[i].width = Cm(w)
    import common as _c
    _c.WIDTH_LOG.append([5.15, 5.15, 5.15])
    from docx.oxml import OxmlElement
    for r in range(rows):
        trPr = t.rows[r]._tr.get_or_add_trPr()
        trPr.append(OxmlElement('w:cantSplit'))
        for c in range(3):
            cell = t.cell(r, c)
            cell.width = Cm(5.15)
            cell.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
            idx = r * 3 + c
            p = cell.paragraphs[0]
            p.alignment = A.CENTER
            p.paragraph_format.first_line_indent = Pt(0)
            p.paragraph_format.space_before = Pt(4)
            p.paragraph_format.space_after = Pt(2)
            p.paragraph_format.line_spacing = 1.0
            cp = cell.add_paragraph()
            cp.alignment = A.CENTER
            cp.paragraph_format.first_line_indent = Pt(0)
            cp.paragraph_format.space_before = Pt(0)
            cp.paragraph_format.space_after = Pt(5)
            cp.paragraph_format.line_spacing = 1.0
            if idx < n:
                fname, desc = items[idx]
                path = os.path.join(SHOT, fname)
                assert os.path.exists(path), path
                p.add_run().add_picture(path, width=Cm(4.8))
                rr = cp.add_run(desc)
            else:
                rr = cp.add_run('')
            rr.font.size = Pt(8)
            rr.font.name = 'Times New Roman'
            rr._element.rPr.rFonts.set(qn_font(), '宋体')
    doc.add_paragraph().paragraph_format.space_after = Pt(2)


def qn_font():
    from docx.oxml.ns import qn
    return qn('w:eastAsia')


'''
s = s[:start] + new + s[end:]

short = {
    1: '图版 1  聊天页：复盘与日常',
    2: '图版 2  观测台首页：七项管理',
    3: '图版 3  时间曲线：240 桶',
    4: '图版 4  人物设定：五滑杆',
    5: '图版 5  任务与调度配置',
    6: '图版 6  悬浮球聊天小窗',
    7: '图版 7  插件编队与自检',
    8: '图版 8  开口闸三线与约束',
    9: '图版 9  全部参数 60 项',
    10: '图版 10  星云散点与记忆卡',
    11: '图版 11  星云分层三重环',
    12: '图版 12  星云高密度视角',
    13: '图版 13  悬浮球空输入态',
    14: '图版 14  悬浮球三档菜单',
    15: '图版 15  悬浮球短句对话',
}
for k, v in short.items():
    s = re.sub(r"'图版 %d  [^']*'" % k, "'%s'" % v, s)

io.open(f, 'w', encoding='utf-8').write(s)
print('patched ok')
