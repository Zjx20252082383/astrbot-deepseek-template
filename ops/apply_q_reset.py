"""Q 表归因复位（2026-12-11）。

为什么不能写成 {"value": 0.3, ...}：`mind/state.py` 的加载是
    {k: clamp(float(v), -0.2, 0.2) for k, v in data["q_table"].items()
     if isinstance(v, (int, float))}
dict 会被 `isinstance` 直接过滤掉 —— 不是报错，是这一项静默消失，Q 表缺键。
而且 clamp 域是 [-0.2, 0.2]，写 0.3 也会被静默钳成 0.2。
所以：状态只存数值 0.2（域上界），归因写进旁路账本 q_reset_log.jsonl。

用法：
    python ops/apply_q_reset.py           # 真写（需先停 AstrBot，否则会被 tick 覆盖）
    python ops/apply_q_reset.py --dry     # 只看会改成什么
"""
import json
import os
import shutil
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATE = os.path.join(ROOT, "data", "plugin_data", "shihai", "mind_state.json")
LOG = os.path.join(ROOT, "data", "plugin_data", "shihai", "q_reset_log.jsonl")

CLAMP_LO, CLAMP_HI = -0.2, 0.2          # mind/state.py:108 与 mind/adapt.py:221 的实际域
REQUESTED = 0.3                          # 用户要求的"积极中性值"
VALUE = min(max(REQUESTED, CLAMP_LO), CLAMP_HI)   # → 0.2

TARGETS = {
    "sing_cover": {"reset_reason": "pre_fix_penalty_decay",
                   "epoch": "pre_1ef211d",
                   "note": "11-11/11-29 三次失败（音源缺失 + ValueError 解包 bug）留下的惩罚脏值，不是'她不适合唱歌'的结论"},
    "draw_share": {"reset_reason": "pre_fix_penalty_decay",
                   "epoch": "pre_1ef211d",
                   "note": "11-19 一次'图片发送失败'留下的 -0.0，之后 16 次成功却没被选中"},
}


def main() -> int:
    dry = "--dry" in sys.argv
    if not os.path.exists(STATE):
        print(f"找不到状态文件：{STATE}")
        return 1
    with open(STATE, "r", encoding="utf-8") as fh:
        st = json.load(fh)
    q = st.get("q_table") or {}
    now = time.time()
    rows = []
    changed = 0
    for key, meta in TARGETS.items():
        before = q.get(key)
        if not isinstance(before, (int, float)):
            print(f"跳过 {key}：当前值不是数值（{before!r}），先确认是不是历史脏格式")
            continue
        if abs(float(before) - VALUE) < 1e-9:
            print(f"{key} 已是 {VALUE}，无需改动")
            continue
        rows.append({
            "ts": round(now, 1),
            "t": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now)),
            "key": key,
            "before": float(before),
            "after": VALUE,
            "requested": REQUESTED,
            "clamped": REQUESTED != VALUE,
            "clamp_domain": [CLAMP_LO, CLAMP_HI],
            **meta,
        })
        changed += 1
        print(f"{key}: {before} → {VALUE}（请求 {REQUESTED}"
              f"{'，被域钳回' if REQUESTED != VALUE else ''}）")
    if not rows:
        print("没有需要复位的键")
        return 0
    if dry:
        print("\n[dry] 以下归因将追加到 q_reset_log.jsonl：")
        for r in rows:
            print(json.dumps(r, ensure_ascii=False))
        return 0
    bak = STATE + ".bak-qreset-" + time.strftime("%m%d%H%M")
    shutil.copy2(STATE, bak)
    print(f"已备份 → {bak}")
    for r in rows:
        q[r["key"]] = r["after"]
    st["q_table"] = q
    tmp = STATE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(st, fh, ensure_ascii=False, indent=2)
    os.replace(tmp, STATE)
    with open(LOG, "a", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    print(f"已写入 {changed} 条复位，归因追加到 {LOG}")
    print("注意：AstrBot 若还在跑，下一次 tick 的 state.save() 会把内存里的旧 Q 写回来 —— 改完必须立刻重启。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
