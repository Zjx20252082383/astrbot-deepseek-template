"""把大额扣款的时间点对齐到日志：看那几秒到底在干什么。"""

import re

LOG = r"E:\Users\zjx\Desktop\deepseek接QQ小号\data\logs\astrbot.log"
WIN = [("10:24:30", "10:26:30"), ("10:39:30", "10:43:30"), ("11:50:00", "11:53:30")]
KW = re.compile(r"使用工具|工具调用|tool|图片|生图|画|语音|tts|sing|唱|image|usage|token|"
                r"cache|模型|provider|请求|响应|错误|失败|视频|douyin", re.I)
TS = re.compile(r"\[(\d{4}-\d{2}-\d{2}) (\d{2}:\d{2}:\d{2})\]")

hits = []
with open(LOG, encoding="utf-8", errors="replace") as f:
    for ln in f:
        m = TS.search(ln)
        if not m:
            continue
        if m.group(1) != "2026-11-21":
            continue
        t = m.group(2)
        for a, b in WIN:
            if a <= t <= b:
                if KW.search(ln):
                    hits.append(ln.rstrip()[:230])
                break

seen = set()
for h in hits:
    if h in seen:
        continue
    seen.add(h)
    print(h)
print("---", len(seen), "行")
