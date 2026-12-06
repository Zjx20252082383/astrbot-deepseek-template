"""记忆库维护 CLI（原 modules/memory_v2.py 的 __main__ 入口）。

合并（2026-12-04）之后引擎住在 modules/memory.py 里，入口挪到这里。

用法（工作目录=插件根）：
    python tools/memory_maint.py                     # 打印条数与衰减自检
    python tools/memory_maint.py --backfill-imp      # 回填重要度
    python tools/memory_maint.py --backfill-imp --force
    python tools/memory_maint.py --degrade-legacy    # 先停 AstrBot 再跑（会整库 save）
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from modules import memory as m  # noqa: E402

DATA_ROOT = Path(__file__).resolve().parents[4] / "data" / "plugin_data" / "astrbot_plugin_qq_toolbox" / "memory_v2"


def main() -> None:
    if "--backfill-imp" in sys.argv:
        m._backfill_imp(DATA_ROOT, force="--force" in sys.argv)
        return
    if "--degrade-legacy" in sys.argv:
        m._degrade_legacy(DATA_ROOT)
        return
    mem = m.MemoryV2(DATA_ROOT)
    print("fact_n", len(mem.facts.items), "event_n", len(mem.events.items))
    print("alpha", m.ALPHA_FACT_NORMAL, m.ALPHA_FACT_CORE, m.ALPHA_EVENT)
    print("decay_1h", m.exp_decay(1.0, m.ALPHA_FACT_NORMAL, 1.0))
    print("decay_10m", m.exp_decay(1.0, m.ALPHA_FACT_NORMAL, 1.0 / 6.0))


if __name__ == "__main__":
    main()
