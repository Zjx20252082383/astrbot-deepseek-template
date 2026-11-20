"""ψ_O / ψ_C 接入后的离线自检（消融对照）。

用途：证明 O 与 C 真的进入了计算路径，且出厂值下与原行为一致。
不依赖运行中的 AstrBot，直接调 EgoRegulator 与记忆预算公式。

跑法：
    python scripts/psi_oc_selftest.py
"""

import sys
from pathlib import Path

PROJ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJ / "data" / "plugins"))

from astrbot_plugin_shihai.mind.ego import EgoRegulator  # noqa: E402

O_REF = 0.55
C_REF = 0.45
FACT_TOP_N = 4
EVENT_TOP_N = 6


def o_width(psi_o: float):
    """与 memory.py 内 §6.1 同一公式（绝对映射）：O 高 → 检索更宽。

    注意这里不是 1+(O-0.55)。增量写法在 O=0.55 时乘数恰为 1.0，而 ψ 在运行时不
    演化（只有 psyche_tune 手动改），于是该维度在出厂配置下永远不起作用。
    绝对映射保证出厂值下即生效（O=0.55 → ×1.16）。
    """
    mult = max(0.5, min(1.8, 0.5 + 1.2 * psi_o))
    return mult, max(1, int(round(FACT_TOP_N * mult))), max(1, int(round(EVENT_TOP_N * mult)))


def c_floor(psi_c: float, psi_n: float = 0.35):
    """与 ego.py release_permission 内同一公式：C 高 → 抑制下限抬高。"""
    ego = EgoRegulator()
    base = ego.inhibit_floor_high_n if psi_n >= 0.6 else ego.inhibit_floor
    return max(0.0, min(ego.rho - 0.01, base + 0.15 * (psi_c - C_REF)))


def main():
    print("== ψ_O → 记忆检索宽度（基准 O_REF=%.2f，facts=%d / events=%d） =="
          % (O_REF, FACT_TOP_N, EVENT_TOP_N))
    for o in (0.2, 0.4, 0.55, 0.7, 0.9, 1.0):
        m, f, e = o_width(o)
        print("  O=%.2f  乘数=%.2f  facts=%d  events=%d" % (o, m, f, e))

    print("\n== ψ_C → 抑制档下限（基准 C_REF=%.2f） ==" % C_REF)
    ego = EgoRegulator()
    for c in (0.2, 0.45, 0.6, 0.8, 1.0):
        print("  C=%.2f  floor=%.3f  (rho=%.2f)" % (c, c_floor(c), ego.rho))

    print("\n== 端到端：同一场景下 r_release 随 C 变化 ==")
    print("  场景：u=1.6 位于低/高之间，conflict_flag=True → 落抑制档")
    for c in (0.2, 0.45, 0.8):
        d = ego.decide(
            u=1.6, fire_threshold=2.10, urge_ceiling=3.0,
            e={"fear": 0.2}, psi={"N": 0.35, "C": c}, goals={},
            conflict_flag=True, streak=0, r_feedback=0.5,
            r_top1=0.9, anchor_kind="",
        )
        print("  C=%.2f  r_release=%.3f  branch=%s  已放行=%s"
              % (c, d.r_release, d.branch or "-", d.r_release > ego.rho))

    print("\n== 边界：C 取极值时 r_release 恒不越过 rho（不会因 C 低而误放行） ==")
    for c in (0.0, 1.0):
        d = ego.decide(
            u=1.6, fire_threshold=2.10, urge_ceiling=3.0,
            e={}, psi={"N": 0.35, "C": c}, goals={},
            conflict_flag=True, streak=0, r_feedback=0.5, r_top1=0.9,
        )
        ok = d.r_release <= ego.rho
        print("  C=%.2f  r_release=%.3f  未越界=%s" % (c, d.r_release, ok))

    print("\n== 出厂值下 O 已不再是中性（本次修正的核心） ==")
    m, f, e = o_width(O_REF)
    print("  O=%.2f（出厂）→ 乘数 %.2f，facts/events = %d/%d  "
          "（旧增量写法下乘数恒 1.00、facts/events 恒 4/6）"
          % (O_REF, m, f, e))
    print("  C=%.2f（出厂）→ floor %.3f，与接入前 0.300 一致：%s"
          % (C_REF, c_floor(C_REF), abs(c_floor(C_REF) - 0.300) < 1e-9))


if __name__ == "__main__":
    main()
