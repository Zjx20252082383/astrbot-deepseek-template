# -*- coding: utf-8 -*-
import json
from pptx import Presentation

path = r"E:\Users\zjx\Desktop\deepseek接QQ小号\core\识海_深度项目调研汇报.pptx"
prs = Presentation(path)
print("SIZE", prs.slide_width, prs.slide_height, "cm=", round(prs.slide_width/360000,2), round(prs.slide_height/360000,2))

def color_of(fill):
    try:
        return str(fill.fore_color.rgb)
    except Exception:
        return None

for i, s in enumerate(prs.slides, 1):
    info = {"i": i, "layout": s.slide_layout.name, "n": len(s.shapes)}
    try:
        bg = s.background.fill
        info["bg"] = color_of(bg) or str(bg.type)
    except Exception:
        info["bg"] = "err"
    shapes = []
    for sh in s.shapes:
        d = {"name": sh.name[:16], "t": str(sh.shape_type).split(" ")[0]}
        d["box"] = [round(sh.left/360000,1), round(sh.top/360000,1), round(sh.width/360000,1), round(sh.height/360000,1)]
        if sh.has_text_frame and sh.text_frame.text.strip():
            tf = sh.text_frame
            d["txt"] = tf.text.replace("\n", " / ")[:60]
            p0 = tf.paragraphs[0]
            if p0.runs:
                r0 = p0.runs[0]
                d["sz"] = r0.font.size.pt if r0.font.size else None
                d["b"] = r0.font.bold
                d["fn"] = r0.font.name
                try:
                    d["fc"] = str(r0.font.color.rgb)
                except Exception:
                    pass
        shapes.append(d)
    info["shapes"] = shapes
    print(json.dumps(info, ensure_ascii=False))