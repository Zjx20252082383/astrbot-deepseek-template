"""把 13 张表情烘成 Animated WebP（帧动画），供悬浮球 Android 侧 ImageDecoder 播放。

为什么不用 AI 出帧：实测 seedream 重绘会连姿势一起改（站姿变合掌、手比心），
帧与帧之间角色形状会跳，看着像闪烁。这里改成纯仿射烘焙，像素级保真：
  · 呼吸帧：整图上下平移 1~2px
  · 眯眼帧：整图纵向压 0.93~0.96，再轻微下移（上眼睑落下来的观感）
  · calm 例外：它有两张真素材（睁眼 expr_calm_open / 闭眼 expr_calm），
    直接做「平时睁、偶尔闭」，中间插一张 35% 混合当半闭。

输出：res/drawable-nodpi/anim_<expr>.webp（256×256，循环）
"""
import os
from PIL import Image

RES = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                   "front_end", "flutter_client", "android", "app", "src",
                   "main", "res", "drawable-nodpi")
SIZE = 256
EXPRS = ["confused", "drool", "excited", "happy", "love", "proud", "sad",
         "sleepy", "stare", "sulk", "surprised"]


def fit(im: Image.Image) -> Image.Image:
    """统一成白底 256 正方形。"""
    im = im.convert("RGB")
    if im.size != (SIZE, SIZE):
        im = im.resize((SIZE, SIZE), Image.LANCZOS)
    return im


def squash(im: Image.Image, sy: float, drop: int = 0) -> Image.Image:
    """纵向压扁并保持画布居中，模拟上眼睑落下 / 呼吸收缩。"""
    w, h = im.size
    inner = im.resize((w, int(h * sy)), Image.LANCZOS)
    canvas = Image.new("RGB", (w, h), (255, 255, 255))
    canvas.paste(inner, (0, (h - inner.size[1]) // 2 + drop))
    return canvas


def shift(im: Image.Image, dy: int) -> Image.Image:
    w, h = im.size
    canvas = Image.new("RGB", (w, h), (255, 255, 255))
    canvas.paste(im, (0, dy))
    return canvas


def save_anim(frames, durations, name):
    out = os.path.join(RES, f"anim_{name}.webp")
    frames[0].save(out, "WEBP", save_all=True, append_images=frames[1:],
                   duration=durations, loop=0, quality=88, method=5)
    return out


def bake_common(name):
    base = fit(Image.open(os.path.join(RES, f"expr_{name}.png")))
    frames = [base, shift(base, -1), squash(base, 0.94, 1),
              squash(base, 0.97, 0), base]
    durations = [700, 600, 120, 140, 700]
    return save_anim(frames, durations, name)


def bake_calm():
    op = fit(Image.open(os.path.join(RES, "expr_calm_open.png")))
    cl = fit(Image.open(os.path.join(RES, "expr_calm.png")))
    half = Image.blend(op, cl, 0.35)
    frames = [op, shift(op, -1), op, half, cl, half, op]
    durations = [700, 500, 500, 110, 900, 110, 600]
    return save_anim(frames, durations, "calm")


if __name__ == "__main__":
    made = [bake_calm()]
    for e in EXPRS:
        made.append(bake_common(e))
    for p in made:
        print(os.path.basename(p), os.path.getsize(p))
