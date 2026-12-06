# -*- coding: utf-8 -*-
import os
from PIL import Image

SHOT = r'E:\Users\zjx\Desktop\deepseek接QQ小号\docs\软创赛\shots'
TASKS = [
    ('shot02.jpg', 0, 2700),
    ('shot04.jpg', 500, 3200),
    ('shot05.jpg', 0, 2700),
    ('shot07.jpg', 0, 2700),
    ('shot08.jpg', 0, 2700),
    ('shot09_0.jpg', 0, 1815),
]
for name, y0, y1 in TASKS:
    src = os.path.join(SHOT, name)
    im = Image.open(src)
    w, h = im.size
    y1 = min(y1, h)
    out = im.crop((0, y0, w, y1)).convert('RGB')
    dst = os.path.join(SHOT, name.replace('.jpg', '_v.jpg'))
    out.save(dst, quality=92, optimize=True)
    print(dst, out.size)
