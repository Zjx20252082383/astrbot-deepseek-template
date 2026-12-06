# -*- coding: utf-8 -*-
"""手动替小满发一次抖音（读 .pending_post.json 里的草稿，起发布进程）。"""
import json
import subprocess
import sys
from pathlib import Path

PROJ = Path(r"E:\Users\zjx\Desktop\deepseek接QQ小号")
MEDIA = PROJ / "data" / "douyin_media"
PENDING = MEDIA / ".pending_post.json"
PY = r"C:\Users\zjx\AppData\Local\Programs\Python\Python311\python.exe"
PUB = PROJ / "scripts" / "douyin_post" / "publish_hold.py"

if not PENDING.exists():
    print("没有待发草稿")
    sys.exit(1)
pend = json.loads(PENDING.read_text(encoding="utf-8"))
video = pend["video"]
title = pend.get("title", "")
caption = pend.get("caption", "")
print("视频:", video)
print("标题:", title)
print("描述:", caption)
if not Path(video).exists():
    print("!! 视频文件不存在")
    sys.exit(2)

cmd = [PY, str(PUB), "--video", video, "--title", title,
       "--caption", caption, "--dir", str(MEDIA), "--hold", "600"]
print("执行:", " ".join(cmd))
p = subprocess.run(cmd, cwd=str(PROJ / "scripts" / "douyin_post"))
print("退出码:", p.returncode)
st = MEDIA / ".douyin_publish_status.json"
if st.exists():
    print("status:", st.read_text(encoding="utf-8"))
else:
    print("status 未生成")
