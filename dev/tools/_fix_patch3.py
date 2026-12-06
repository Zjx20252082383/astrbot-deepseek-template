# -*- coding: utf-8 -*-
from pathlib import Path

f = Path(r"E:\Users\zjx\Desktop\deepseek接QQ小号\tools\_patch_no_confirm_v3.py")
lines = f.read_text(encoding="utf-8").split("\n")


def replace_block(end_marker, new_lines):
    """从包含 end_marker 的行往上找到以 sub( 开头的行，整块换掉。"""
    i = next(i for i, l in enumerate(lines) if end_marker in l)
    j = i
    while j > 0 and not lines[j].lstrip().startswith("sub("):
        j -= 1
    lines[j:i + 1] = new_lines
    return j


block1 = [
    "cut(lambda l: l.strip().startswith('return (\"手上没有等着发的作品'),",
    "    lambda l: l.strip().endswith('停在发布前，你再说发。\")'),",
    "    ['            return (\"手上没有待发的作品。先说一句要发什么，\"',",
    "     '                    \"我画好、配好音，直接发出去。\")'], \"发布空手回话\")",
]

block2 = [
    "cut(lambda l: l.strip().startswith('match: str = \"\", reply_text: str = \"\",'),",
    "    lambda l: l.strip() == 'confirm: bool = False):',",
    "    ['                                    match: str = \"\", reply_text: str = \"\"):'], \"reply 签名\")",
]

replace_block('"发布空手回话")', block1)
replace_block('"reply 签名")', block2)

f.write_text("\n".join(lines), encoding="utf-8")
print("patched")