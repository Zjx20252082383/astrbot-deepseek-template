"""细看两个大额时间点 + 找图像/画图计费证据 + 找 token 用量字段。"""

import re

LOG = r"E:\Users\zjx\Desktop\deepseek接QQ小号\data\logs\astrbot.log"
TS = re.compile(r"\[(\d{4}-\d{2}-\d{2}) (\d{2}:\d{2}:\d{2})\]")
WIN = [("10:25:20", "10:26:20"), ("10:42:20", "10:43:20")]
IMG = re.compile(r"qwen-image|wanx|image_synth|生图|画图|图片生成|文生图|image_gen", re.I)
USE = re.compile(r"total_tokens|prompt_tokens|usage", re.I)

wins = {w: [] for w in WIN}
img, use = set(), []
with open(LOG, encoding="utf-8", errors="replace") as f:
    for ln in f:
        m = TS.search(ln)
        if not m or m.group(1) != "2026-11-21":
            continue
        t = m.group(2)
        for w in WIN:
            if w[0] <= t <= w[1]:
                wins[w].append(ln.rstrip()[:200])
        if IMG.search(ln):
            img.add(ln.rstrip()[:180])
        if USE.search(ln) and len(use) < 6:
            use.append(ln.rstrip()[:260])

for w in WIN:
    print("=== 窗口", w)
    for ln in wins[w][:40]:
        print(ln)
    print("(共 %d 行)" % len(wins[w]))

print("\n=== 设计/图像相关日志（去重，最多 25 条）")
for ln in sorted(img)[:25]:
    print(ln)

print("\n=== usage 字段样本")
for ln in use:
    print(ln)
