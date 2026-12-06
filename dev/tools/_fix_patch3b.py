# -*- coding: utf-8 -*-
"""修补 _patch_no_confirm_v3.py：去掉误加的 load()（它把前面的删除全重置了），
再加入「草稿复用」块。"""
from pathlib import Path

f = Path(r"E:\Users\zjx\Desktop\deepseek接QQ小号\tools\_patch_no_confirm_v3.py")
lines = f.read_text(encoding="utf-8").split("\n")

# 1. 删掉 # 3 后面那行孤立的 load()
for i, l in enumerate(lines):
    if l.strip() == "load()" and i > 0 and "内部方法改名" in lines[i - 1]:
        del lines[i]
        break

# 2. 在 # 13 标记前插入草稿复用
block = [
    "# 14. 草稿复用：caption 留空 = 直接发上一次没发出去的草稿，不重画不重配",
    "sub('        caption = (caption or \"\").strip()\\n        if not caption:\\n            return \"文案是空的，先想好要说什么。\"',",
    "    '        caption = (caption or \"\").strip()\\n'",
    "    '        if not caption:\\n'",
    "    '            # 2026-11-21：手里有没发出去的草稿就直接发它，不重画不重配\\n'",
    "    '            if pending_file.exists():\\n'",
    "    '                try:\\n'",
    "    '                    pend = json.loads(pending_file.read_text(encoding=\"utf-8\"))\\n'",
    "    '                    v = Path(str(pend.get(\"video\") or \"\"))\\n'",
    "    '                    ts = float(pend.get(\"ts\") or 0)\\n'",
    "    '                    if v.exists() and (not ts or time.time() - ts < 6 * 3600):\\n'",
    "    '                        logger.info(\"[post_douyin] 复用上一次草稿，直接发\")\\n'",
    "    '                        return await self._publish_pending(pending_file, state_file, proj)\\n'",
    "    '                except Exception:  # noqa: BLE001 - 草稿坏了就当没有\\n'",
    "    '                    pass\\n'",
    "    '            return \"文案是空的，先想好要说什么。\"',",
    "    \"草稿复用\")",
    "",
    "sub('            caption(string): 描述正文，平时一两句话、100 字以内，不要和 title 重复',",
    "    '            caption(string): 描述正文，平时一两句话、100 字以内，不要和 title 重复；'",
    "    '留空则直接把上一次没发出去的草稿发出去（不重画不重配）', \"文档串补充\")",
    "",
]
for i, l in enumerate(lines):
    if l.startswith("# 13. 标记"):
        lines[i:i] = block
        break

f.write_text("\n".join(lines), encoding="utf-8")
print("patch script fixed")
