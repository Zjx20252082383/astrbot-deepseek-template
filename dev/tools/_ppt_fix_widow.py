# -*- coding: utf-8 -*-
from pptx import Presentation
SRC=r"E:\Users\zjx\Desktop\deepseek接QQ小号\core\识海_深度项目调研汇报.pptx"
prs=Presentation(SRC)
REPL=[
 ("2351 个节点按重要性定半径、按时间分配角度：中心是执念，外圈是尘埃。",
  "2351 个节点按重要度定半径、按时间分角度，中心是执念"),
 ("抖音巡逻与点赞监测、短信、课表以插件接入，能力可插拔、可独立停用。",
  "抖音巡逻、短信、课表等以插件接入，能力可插拔、可停用"),
 ("探索同样受冲动与闸门约束，有配额、有日志，不会退化成刷屏机器人。",
  "探索受冲动与闸门约束，有配额、有日志，不会变成刷屏机"),
]
for s in prs.slides:
    for sh in s.shapes:
        if not sh.has_text_frame: continue
        for p in sh.text_frame.paragraphs:
            for r in p.runs:
                for a,b in REPL:
                    if a in r.text:
                        r.text=r.text.replace(a,b)
prs.save(SRC)
print("ok")