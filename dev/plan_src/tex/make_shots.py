# -*- coding: utf-8 -*-
"""把 15 张截图拼成 3 张 3x2 版式图，每格带短标签，避免 Word 表格裁切。
"""
import os
from PIL import Image, ImageDraw, ImageFont

BASE = os.path.dirname(os.path.abspath(__file__))
SHOT = os.path.join(os.path.dirname(BASE), 'shots')
FONT = ImageFont.truetype(r'C:\Windows\Fonts\msyh.ttc', 40)

GROUPS = [
    ([('p01.jpg', '图版 1  聊天页：复盘与日常'),
      ('p02.jpg', '图版 2  观测台首页：七项管理'),
      ('p03.jpg', '图版 3  时间曲线：240 桶'),
      ('p04.jpg', '图版 4  人物设定：五滑杆'),
      ('p05.jpg', '图版 5  任务与调度配置'),
      ('p06.jpg', '图版 6  悬浮球聊天小窗')], 'm_g1.png'),
    ([('p07.jpg', '图版 7  插件编队与自检'),
      ('p08.jpg', '图版 8  开口闸三线与约束'),
      ('p09.jpg', '图版 9  全部参数 60 项'),
      ('p10.jpg', '图版 10  星云散点与记忆卡'),
      ('p11.jpg', '图版 11  星云分层三重环'),
      ('p12.jpg', '图版 12  星云高密度视角')], 'm_g2.png'),
    ([('p13.jpg', '图版 13  悬浮球空输入态'),
      ('p14.jpg', '图版 14  悬浮球三档菜单'),
      ('p15.jpg', '图版 15  悬浮球短句对话')], 'm_g3.png'),
]

CELL_W = 780
LABEL_H = 56
PAD = 20
GAP = 26


def build(items, out):
    cols = 3
    rows = (len(items) + cols - 1) // cols
    cell_h = int(items[0][0] and Image.open(os.path.join(SHOT, items[0][0])).height)
    W = cols * CELL_W + (cols + 1) * GAP
    H = rows * (cell_h + LABEL_H) + (rows + 1) * GAP
    canvas = Image.new('RGB', (W, H), (255, 255, 255))
    d = ImageDraw.Draw(canvas)
    for i, (fn, label) in enumerate(items):
        r, c = divmod(i, cols)
        x = GAP + c * (CELL_W + GAP)
        y = GAP + r * (cell_h + LABEL_H + GAP)
        im = Image.open(os.path.join(SHOT, fn)).convert('RGB')
        if im.size[0] != CELL_W or im.size[1] != cell_h:
            im = im.resize((CELL_W, cell_h), Image.LANCZOS)
        canvas.paste(im, (x, y))
        d.rectangle([x, y, x + CELL_W - 1, y + cell_h - 1], outline=(214, 219, 226), width=2)
        tw = d.textlength(label, font=FONT)
        d.text((x + (CELL_W - tw) / 2, y + cell_h + 8), label, font=FONT, fill=(68, 68, 68))
    canvas.save(os.path.join(SHOT, out), quality=92)
    print(out, canvas.size)


for items, out in GROUPS:
    build(items, out)
