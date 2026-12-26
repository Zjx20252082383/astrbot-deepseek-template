# -*- coding: utf-8 -*-
"""下载新一套表情（白底）→ 去白底 → 裁边 → 覆盖 assets/expr，并生成对照拼图。
"""
import os
import shutil
import urllib.request

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

APP = os.path.dirname(os.path.abspath(__file__))
EXPR = os.path.join(APP, "assets", "expr")
BAK = os.path.join(APP, "assets", "expr_old")

SRC = {
    "happy": "https://aka.doubaocdn.com/s/k9CuBxUUZd",
    "love": "https://aka.doubaocdn.com/s/MwoH4nUEra",
    "sulk": "https://aka.doubaocdn.com/s/AcAUkFfjKD",
    "sleepy": "https://aka.doubaocdn.com/s/lM26p8ltWg",
    "confused": "https://aka.doubaocdn.com/s/tuh0abltdJ",
    "surprised": "https://aka.doubaocdn.com/s/Ut1wR5KpT7",
    "stare": "https://aka.doubaocdn.com/s/lzpPnBkaUs",
    "proud": "https://aka.doubaocdn.com/s/XJJnktEKVL",
    "excited": "https://aka.doubaocdn.com/s/gknU9UkYIG",
    "drool": "https://aka.doubaocdn.com/s/mVExcI4UnP",
    "sad": "https://aka.doubaocdn.com/s/gxQeHAmbG3",
    "calm": "https://aka.doubaocdn.com/s/faADjd6QN1",
}


def strip_white(im, thresh=246):
    im = im.convert("RGBA")
    a = np.array(im)
    h, w = a.shape[:2]
    whiteish = (a[:, :, 0] >= thresh) & (a[:, :, 1] >= thresh) & (a[:, :, 2] >= thresh)
    seen = np.zeros((h, w), dtype=bool)
    stack = []
    for x in range(w):
        for y in (0, h - 1):
            if whiteish[y, x]:
                stack.append((y, x))
    for y in range(h):
        for x in (0, w - 1):
            if whiteish[y, x]:
                stack.append((y, x))
    while stack:
        y, x = stack.pop()
        if seen[y, x]:
            continue
        seen[y, x] = True
        for dy, dx in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            ny, nx = y + dy, x + dx
            if 0 <= ny < h and 0 <= nx < w and not seen[ny, nx] and whiteish[ny, nx]:
                stack.append((ny, nx))
    a[:, :, 3] = np.where(seen, 0, a[:, :, 3])
    out = Image.fromarray(a, "RGBA")
    # 收一圈 alpha，去掉贴边的白边
    r, g, b, al = out.split()
    al = al.filter(ImageFilter.MinFilter(3))
    return Image.merge("RGBA", (r, g, b, al))


def main():
    os.makedirs(EXPR, exist_ok=True)
    if os.path.isdir(EXPR) and not os.path.isdir(BAK):
        shutil.copytree(EXPR, BAK)
    tmp = os.path.join(APP, "assets", "_tmp")
    os.makedirs(tmp, exist_ok=True)
    for name, url in SRC.items():
        p = os.path.join(tmp, name + "_raw.png")
        urllib.request.urlretrieve(url, p)
        im = strip_white(Image.open(p))
        bb = im.getbbox()
        if bb:
            im = im.crop(bb)
        im.save(os.path.join(EXPR, name + ".png"))
        print(name, im.size)

    names = sorted(SRC.keys())
    cell = 210
    cols = 4
    rows = (len(names) + cols - 1) // cols
    sheet = Image.new("RGB", (cols * cell, rows * (cell + 20)), (255, 255, 255))
    d = ImageDraw.Draw(sheet)
    for i, n in enumerate(names):
        r, c = divmod(i, cols)
        sp = Image.open(os.path.join(EXPR, n + ".png"))
        sp.thumbnail((cell - 12, cell - 12), Image.LANCZOS)
        bg = Image.new("RGBA", (cell, cell), (255, 255, 255, 255))
        bg.paste(sp, ((cell - sp.width) // 2, (cell - sp.height) // 2), sp)
        sheet.paste(bg.convert("RGB"), (c * cell, r * (cell + 20) + 20))
        d.text((c * cell + 6, r * (cell + 20) + 3), n, fill=(25, 25, 25))
    sheet.save(os.path.join(APP, "assets", "_check.png"))
    shutil.rmtree(tmp, ignore_errors=True)
    print("check saved")


if __name__ == "__main__":
    main()
