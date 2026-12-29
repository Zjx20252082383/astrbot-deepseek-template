# -*- coding: utf-8 -*-
"""仓库路径唯一定义处。

data/plugins 是指向 src/plugins 的 junction，两边 __file__ 层数不同，
不能按 parents[N] 硬推；向上找同时有 config/、data/、.gitignore 的目录。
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
