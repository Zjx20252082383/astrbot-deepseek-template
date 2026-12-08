# -*- coding: utf-8 -*-
import os
from PIL import Image

SHOT = r'E:\Users\zjx\Desktop\deepseek接QQ小号\docs\软创赛\shots'
JOBS = [
    ('shot01.jpg', None), ('shot02.jpg', (0, 2700)), ('shot03.jpg', None),
    ('shot04.jpg', (500, 3200)), ('shot05.jpg', (0, 2700)), ('shot06.jpg', None),
    ('shot07.jpg', (0, 2700)), ('shot08.jpg', (0, 2700)), ('shot09_0.jpg', (0, 1815)),
    ('shot10.jpg', None), ('shot11.jpg', None), ('shot12.jpg', None),
    ('shot13.jpg', None), ('shot14.jpg', None), ('shot15.jpg', None),
]
for i, (name, box) in enumerate(JOBS, 1):
    im = Image.open(os.path.join(SHOT, name)).convert('RGB')
    if box:
        im = im.crop((0, box[0], im.size[0], min(box[1], im.size[1])))
    w, h = im.size
    nw = 780
    im = im.resize((nw, int(h * nw / w)), Image.LANCZOS)
    dst = os.path.join(SHOT, 'p%02d.jpg' % i)
    im.save(dst, quality=86, optimize=True)
    print(dst, im.size, os.path.getsize(dst) // 1024, 'KB')
