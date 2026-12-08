"""兼容入口：真身已迁到 dev/tools/voice_archive_merge.py（2026-12-08 目录整理）。

历史定时任务仍是 `python tools\\voice_archive_merge.py`，保留这个转发壳，
避免旧调用断掉。新代码请直接调用 dev/tools 下的真身。
"""
import runpy
import sys
from pathlib import Path

REAL = Path(__file__).resolve().parent.parent / "dev" / "tools" / "voice_archive_merge.py"

if __name__ == "__main__":
    sys.argv[0] = str(REAL)
    runpy.run_path(str(REAL), run_name="__main__")
