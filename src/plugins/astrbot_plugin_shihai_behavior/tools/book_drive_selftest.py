"""本子 × 自主动手 的整合自测：代码只决定"什么时候有空"，"做什么"归她。

2026-12-03 鑫鑫：「modules/self_drive.py 能和刚写的整合一下吗」
整合口径：
  · 这一层保留"什么时候有空"（时间窗/额度/间隔/聊着天让路）——这是钟表和预算，不是替她选事；
  · 到点了、闲下来了，先递她自己写的那一条（她原话入 prompt，一字不改）；
  · 她没写过，才退回原来的固定动作库；
  · 她做没做、收没收由 close_wish 定，代码不代收，只在账本里记 wish_id。

跑法：python tools/book_drive_selftest.py
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
PLUGIN = HERE.parent
sys.path.insert(0, str(PLUGIN))
tmp_root = tempfile.mkdtemp(prefix="drvbook_")
os.environ["SHIHAI_BOOK_DIR"] = tmp_root

from modules import self_book as sb  # noqa: E402
from modules import self_drive as sd  # noqa: E402

FAIL = 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global FAIL
    print(("  [PASS] " if cond else "  [FAIL] ") + name + (f"  << {detail}" if detail else ""))
    if not cond:
        FAIL += 1


class FakeProvider:
    def __init__(self, text: str):
        self.text = text
        self.prompts = []

    async def text_chat(self, prompt="", system_prompt="", **kw):
        self.prompts.append(prompt)
        return type("R", (), {"completion_text": self.text})()


class FakePlugin:
    def __init__(self, provider):
        self.context = object()
        self.sender = None
        self._memv2 = None
        self._transcript = None
        self._provider = provider

    def cfg(self, group, key, default=None):
        return default


def make_drive(provider, data_dir: Path) -> sd.SelfDrive:
    obj = sd.SelfDrive.__new__(sd.SelfDrive)
    obj.plugin = FakePlugin(provider)
    obj.data_dir = data_dir
    obj.state_path = data_dir / "self_drive_state.json"
    obj.ledger_path = data_dir / "self_ledger.jsonl"
    obj._st = {"last_at": 0.0, "day": "", "today_n": 0}
    sd.pick_provider = lambda *a, **k: provider  # type: ignore[assignment]
    obj.study = None
    return obj


def main() -> int:
    data_dir = Path(tmp_root)
    now = time.time()

    print("D1 本子空着 → 退回原来的动作库")
    drv = make_drive(FakeProvider("无所谓"), data_dir)
    check("本子空时不自造条目", drv._pick_wish() is None, "")
    fallback = drv._pick_action({"boredom": 0.5, "curiosity": 0.3}, [])
    check("仍能退回固定动作", fallback is not None and fallback["id"] != "own_wish",
          str(fallback and fallback["id"]))

    print("\nD2 她写过、还没到点 → 先递她那条，原话一字不改")
    w = sb.add("想把书架上那本没读完的书翻到第三章", when="+5h", now=now)
    act = drv._pick_wish()
    check("拿到的是 own_wish", act is not None and act["id"] == "own_wish", str(act and act.get("id")))
    check("带了她那条的编号", act.get("wish_id") == w["id"], str(act and act.get("wish_id")))
    check("prompt 里是她原话", "想把书架上那本没读完的书翻到第三章" in act["ask"],
          act["ask"][:60])
    check("不替她写内容/不替她定做法",
          "往前挪一点" in act["ask"] and "先放着" in act["ask"], "")
    check("没有第二人称命令「你必须」", "必须" not in act["ask"], "")

    print("\nD3 到点的那条不在自主动手里抢（两份提醒不重叠）")
    sb.add("到点该跟鑫鑫说的一句话", when="+1m", now=now - 120)  # 已经过点
    act2 = drv._pick_wish()
    check("挑到的仍是不定时那条", act2 and act2.get("wish_id") == w["id"],
          str(act2 and act2.get("wish_id")))

    print("\nD4 同一条递过一次，24 小时内不再递")
    sb.note_offer(w["id"], now=now)
    act3 = drv._pick_wish()
    check("刚递过就不递了", act3 is None or act3.get("wish_id") != w["id"],
          str(act3 and act3.get("wish_id")))
    fresh = sb.add("另一件小事：给明天的课写三行提纲", when="", now=now)
    act4 = make_drive(FakeProvider("x"), data_dir)._pick_wish()
    check("换到下一条", act4 and act4.get("wish_id") == fresh["id"],
          str(act4 and act4.get("wish_id")))

    print("\nD5 跑一次真实流程：账本挂 wish_id，本子不被代码代收")
    drv2 = make_drive(FakeProvider("翻了两页，第三章讲的是关于孤独的边界，我抄了一句。"), data_dir)
    asyncio.run(drv2._run({"id": "own_wish", "label": "照自己本子上写的往前挪一步",
                           "needs": "", "wish_id": fresh["id"],
                           "ask": "你本子上写着：「另一件小事」。现在要不要往前挪一点？"},
                          {"e": {"happy": 0.02}},
                          {"boredom": 0.5, "curiosity": 0.3, "score": 0.5, "idle_h": 3.2}))
    rows = [json.loads(l) for l in drv2.ledger_path.read_text(encoding="utf-8").splitlines() if l.strip()]
    check("账本记了这次动手", bool(rows), str(len(rows)))
    check("账本挂了 wish_id", rows and rows[-1].get("wish_id") == fresh["id"],
          str(rows[-1].get("wish_id") if rows else None))
    st = next(r for r in sb.rows() if r["id"] == fresh["id"])
    check("本子仍是 open：收不收由她 close_wish 定", st["status"] == "open", st["status"])
    check("offer 记了一笔", int(st.get("offered_n") or 0) >= 1, str(st.get("offered_n")))

    print("\nD6 开关关掉 → 完全退回旧行为")
    d3 = make_drive(FakeProvider("x"), data_dir)

    def cfg_off(group, key, default=None):
        return False if key == "use_wishes" else default

    d3.plugin.cfg = cfg_off  # type: ignore[assignment]
    check("use_wishes=False 时不递本子", d3._pick_wish() is None, "")

    print("\n" + "=" * 60)
    if FAIL:
        print(f"失败 {FAIL} 项")
        return 1
    print("全部通过。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
