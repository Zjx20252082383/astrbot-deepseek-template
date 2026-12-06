# -*- coding: utf-8 -*-
"""2026-11-21：把「图书馆前台值班」这条账改成每周重复。

必须**在 AstrBot 停止时**跑：账本在内存里也有一份，运行时改文件会被
save() 覆盖回去。

用法：
    python tools\\_fix_duty_weekly.py            # 只预览
    python tools\\_fix_duty_weekly.py --apply    # 真写
"""
import importlib.util
import sys
import time
from pathlib import Path

PLUG = Path(r"E:\Users\zjx\Desktop\deepseek接QQ小号\data\plugins\astrbot_plugin_shihai_behavior")
LEDGER = Path(r"E:\Users\zjx\Desktop\deepseek接QQ小号\data\plugin_data\astrbot_plugin_qq_toolbox\memory_v2\commitments.json")
KEY = "图书馆"

spec = importlib.util.spec_from_file_location("cm_fix", PLUG / "modules" / "commitments.py")
cm = importlib.util.module_from_spec(spec)
sys.modules["cm_fix"] = cm
spec.loader.exec_module(cm)


def main():
    apply = "--apply" in sys.argv
    if not LEDGER.exists():
        print("账本不存在:", LEDGER)
        return 1
    l = cm.CommitmentLedger(LEDGER)
    hit = 0
    for it in l.items.values():
        if it.status != cm.STATUS_OPEN or KEY not in str(it.text):
            continue
        hit += 1
        due = time.strftime("%m-%d %H:%M", time.localtime(it.due_ts)) if it.due_ts else "-"
        print(f"  账 {it.cid}  status={it.status} repeat={it.repeat or '(一次性)'} "
              f"due={due}  «{it.text}»")
        if it.repeat == "weekly" and it.reminded_ts == 0.0:
            print("    已是每周重复，跳过")
            continue
        if apply:
            it.repeat = "weekly"
            it.reminded_ts = 0.0
            print("    → 改 weekly")
        else:
            print("    → (预览) 将改 weekly")
    if not hit:
        print("没找到 open 状态的「图书馆」账，检查账本")
        return 1
    if apply:
        l.save()
        print(f"已写回 {LEDGER}（{hit} 条）")
    else:
        print("预览结束，加 --apply 才写")
    return 0


if __name__ == "__main__":
    sys.exit(main())
