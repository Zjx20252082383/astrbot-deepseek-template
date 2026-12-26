# -*- coding: utf-8 -*-
"""仓库根的唯一定义处。

不能按 __file__ 的层数硬推：data/plugins/<pkg>/ 与 src/plugins/<pkg>/ 层数不同，
同一条 parents[N] 对根目录文件成立，对 modules/、tools/ 里的文件就指偏一层。
所以向上找带 config/、data/、.gitignore 的那一级，其余模块只 import 这里的常量。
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
