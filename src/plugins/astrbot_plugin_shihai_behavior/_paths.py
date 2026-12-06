# -*- coding: utf-8 -*-
"""仓库路径锚点（2026-12-04 目录重构后）。

为什么单独一个文件：原先把仓库根写成 Path(__file__).resolve().parents[3]，
那只在 data/plugins/<pkg>/ 的旧布局里成立。搬到 src/plugins/<pkg>/ 后，
同一条式子对根目录文件还对，对 modules/、tools/ 里的文件就指到 src 去了。
这里改成「往上找同时有 config/ 与 data/ 的那一层」，布局再动也不会错。
"""
from pathlib import Path


def _find_repo() -> Path:
    here = Path(__file__).resolve()
    for p in here.parents:
        if (p / "config").is_dir() and (p / "data").is_dir() and (p / ".gitignore").exists():
            return p
    for p in here.parents:
        if (p / "data" / "plugin_data").is_dir():
            return p
    return here.parents[4]


REPO = _find_repo()
DATA = REPO / "data"
PLUGIN_DATA = DATA / "plugin_data"
FRONT_END = REPO / "src" / "front_end"
