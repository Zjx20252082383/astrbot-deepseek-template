# -*- coding: utf-8 -*-
"""改上下文窗口：max 30→40 轮、dequeue 10→30 轮（积满后一次性重开）。

依据 core/decisions/README.md ADR-002：dequeue=1 时前缀逐轮位移，每轮全价重算历史；
一次丢一大段、其余轮次前缀不动，稳定态命中才上得去。
保留 UTF-8 BOM（AstrBot 读这文件时带 BOM），改前先备份到 backups/。
"""
import json
import shutil
from datetime import datetime
from pathlib import Path

ROOT = Path(r"E:\Users\zjx\Desktop\deepseek接QQ小号")
CFG = ROOT / "data" / "cmd_config.json"

NEW = {"max_context_length": 40, "dequeue_context_length": 30}


def main():
    raw = CFG.read_bytes()
    bom = raw.startswith(b"\xef\xbb\xbf")
    data = json.loads(raw.decode("utf-8-sig"))

    bak = ROOT / "backups" / ("cmd_config_%s.json" % datetime.now().strftime("%Y%m%d_%H%M%S"))
    bak.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(CFG, bak)
    print("备份:", bak.name)

    ps = data.get("provider_settings", {})
    old = {k: ps.get(k) for k in NEW}
    ps.update(NEW)
    data["provider_settings"] = ps

    text = json.dumps(data, ensure_ascii=False, indent=2)
    CFG.write_text(text, encoding="utf-8-sig" if bom else "utf-8")

    print("旧值:", old)
    print("新值:", {k: ps.get(k) for k in NEW})
    print("BOM:", bom)


if __name__ == "__main__":
    main()
