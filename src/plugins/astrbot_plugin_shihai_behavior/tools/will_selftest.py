"""意愿格 / 沉默权 的本地实测（不是语法检查，是变量追踪）。

跑法（Windows）：
    & "C:\\Users\\zjx\\AppData\\Local\\Programs\\python\\Python311\\python.exe" `
      "E:\\Users\\zjx\\Desktop\\deepseek接QQ小号\\data\\plugins\\astrbot_plugin_shihai_behavior\\tools\\will_selftest.py"

不连 AstrBot、不发消息、不碰真实数据目录：
  · 状态写进临时目录（SHIHAI_WILL_DIR）
  · honor_hold 用假 event / 假 chain 驱动，验证"清空 chain → 发送阶段跳过"
每个用例都打印出入参、格子前后值、账本行数、闸门计数，失败就退出码 1。
"""

from __future__ import annotations

import importlib.util
import json
import os
import re
import shutil
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
PLUGIN = HERE.parent
WILL_PY = PLUGIN / "modules" / "will.py"
MAIN_PY = PLUGIN / "main.py"

FAILS: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    print(("  [PASS] " if cond else "  [FAIL] ") + name + (f"  << {detail}" if detail and not cond else ""))
    if not cond:
        FAILS.append(name + (f" ({detail})" if detail else ""))


def load_will(tmp: Path):
    os.environ["SHIHAI_WILL_DIR"] = str(tmp)
    spec = importlib.util.spec_from_file_location("will_under_test", WILL_PY)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


class Plain:
    def __init__(self, text: str):
        self.text = text


class Chain(list):
    pass


class Result:
    def __init__(self, text: str):
        self.chain = Chain([Plain(text)]) if text else Chain()


class FakeEvent:
    """只实现 honor_hold 用到的三个入口，避免把 AstrBot 拖进来。"""

    def __init__(self, text: str = "", extra: dict | None = None,
                 sender: str = "10000001", origin: str = "qq:FriendMessage:10000001"):
        self._result = Result(text)
        self._extra = dict(extra or {})
        self._sender = sender
        self.unified_msg_origin = origin

    def get_result(self):
        return self._result

    def get_extra(self, key: str, default=None):
        return self._extra.get(key, default)

    def set_extra(self, key: str, value):
        self._extra[key] = value

    def get_sender_id(self):
        return self._sender


def reset(tmp: Path) -> None:
    if tmp.exists():
        shutil.rmtree(tmp)
    tmp.mkdir(parents=True, exist_ok=True)


def show_state(mod) -> str:
    st = mod.load()
    return json.dumps(st.get("fields") or {}, ensure_ascii=False)


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="shihai_will_"))
    mod = load_will(tmp)
    print(f"will.py = {WILL_PY}")
    print(f"临时状态目录 = {tmp}\n")

    # ---------- S1 空就是空 ----------
    print("S1 空格不设默认")
    reset(tmp)
    v = mod.get("want_talk")
    block = mod.render_block()
    check("get() 返回 None（不设默认、不按情绪折算）", v is None, repr(v))
    check("提示块里写「空着」", "空着" in block)
    check("提示块里给出「说不说由你」的出口", "self_gate" in block and "SILENT" in block)
    print(f"  变量：fields={show_state(mod)}  ledger={len(mod.recent_ledger(99))}\n")

    # ---------- S2 首填 ----------
    print("S2 首次填格")
    r = mod.fill_self("want_talk", "不太想，脑子乱", "今天不想解释太多")
    check("写入成功", bool(r.get("ok")), str(r))
    check("旧值是 None（首填）", r.get("old") is None, repr(r.get("old")))
    check("账本追加 1 行", len(mod.recent_ledger(99)) == 1)
    check("序号从 1 开始", r.get("seq") == 1, str(r.get("seq")))
    print(f"  变量：old={r.get('old')} new={r.get('new')} seq={r.get('seq')} fields={show_state(mod)}\n")

    # ---------- S3 改填保留旧值 ----------
    print("S3 二次填格（旧值必须留在账本里）")
    r2 = mod.fill_self("want_talk", "还是想的，只是嘴懒", "想找个不费劲的说法")
    led = mod.recent_ledger(99)
    check("旧值 = 上一次的值", r2.get("old") == "不太想，脑子乱", repr(r2.get("old")))
    check("账本 2 行（追加式，不改写）", len(led) == 2, str(len(led)))
    check("状态里只留最新值", mod.get("want_talk") == "还是想的，只是嘴懒")
    check("序号递增到 2", r2.get("seq") == 2, str(r2.get("seq")))
    check("提示块能读回两条留痕", mod.render_block().count("→") >= 2)
    print(f"  变量：seq={r2.get('seq')} ledger_rows={len(led)} fields={show_state(mod)}")
    print(f"  diff 视图：\n    " + mod.ledger_diff(4).replace("\n", "\n    ") + "\n")

    # ---------- S4 没理由不许改（"跟没填一样"的反面） ----------
    print("S4 没有理由的改动被拒")
    before = len(mod.recent_ledger(99))
    r3 = mod.fill_self("why", "懒得说", "")
    check("被拒", not r3.get("ok"), str(r3))
    check("账本行数不变", len(mod.recent_ledger(99)) == before)
    check("值没被改", mod.get("why") is None)
    print(f"  变量：error={r3.get('error')} ledger={len(mod.recent_ledger(99))}\n")

    # ---------- S5 清空也留痕 ----------
    print("S5 清空一格（同样留痕）")
    mod.fill_self("why", "不想解释", "先记下原因")
    r4 = mod.fill_self("why", "", "这格不想留了")
    check("清空成功", bool(r4.get("ok")) and r4.get("new") is None, str(r4))
    check("字段已移除", mod.get("why") is None, repr(mod.get("why")))
    check("留痕里记了「清空」", any(x.get("new") is None for x in mod.recent_ledger(9)))
    print(f"  变量：old={r4.get('old')} new={r4.get('new')} fields={show_state(mod)}\n")

    # ---------- S6 闸门：群聊 ----------
    print("S6 闸门·群聊普通成员 @ 她")
    reset(tmp)
    ctx = dict(surface="reactive", is_group=True, sender_is_owner=False, at_me=True)
    j = mod.judge(**ctx)
    check("允许沉默", j["decision"] == "hold", str(j))
    check("理由写明是她自己选", "她自己选" in j["reason"], j["reason"])
    print(f"  变量：decision={j['decision']} forced={j['forced']} reason={j['reason']}\n")

    print("S7 闸门·群里鑫鑫点名")
    j = mod.judge(surface="reactive", is_group=True, sender_is_owner=True, at_me=True)
    check("必须回", j["decision"] == "speak" and j["forced"], str(j))
    print(f"  变量：decision={j['decision']} reason={j['reason']}\n")

    # ---------- S8 闸门：私聊预算 ----------
    print("S8 闸门·私聊：首次放行 / 3 小时内再吞被拒 / 4 小时后放行")
    reset(tmp)
    t0 = time.mktime((2026, 12, 1, 9, 0, 0, 0, 0, -1))
    j1 = mod.judge(surface="reactive", is_group=False, sender_is_owner=True, at_me=False, ts=t0)
    check("首次允许", j1["decision"] == "hold", str(j1))
    mod.record_decision("hold", surface="reactive", why="试试", ts=t0)
    j2 = mod.judge(surface="reactive", is_group=False, sender_is_owner=True, at_me=False, ts=t0 + 60)
    check("60 秒后再吞被拒（冷却）", j2["decision"] == "speak" and j2["forced"], str(j2))
    check("拒绝理由带分钟数", "分钟" in j2["reason"], j2["reason"])
    j3 = mod.judge(surface="reactive", is_group=False, sender_is_owner=True, at_me=False, ts=t0 + 4 * 3600)
    check("4 小时后放行", j3["decision"] == "hold", str(j3))
    print(f"  变量：t0 hold={j1['decision']} t0+60s={j2['decision']} t0+4h={j3['decision']}")
    print(f"        budget(holds_today={j3['budget']['holds_today']}, "
          f"since_last_hold={j3['budget']['since_last_hold'] / 3600:.1f}h)\n")

    print("S9 闸门·私聊当天上限")
    reset(tmp)
    for i in range(2):
        mod.record_decision("hold", surface="reactive", why=f"第{i + 1}次", ts=t0 + i * 4 * 3600)
    j = mod.judge(surface="reactive", is_group=False, sender_is_owner=True, at_me=False,
                  ts=t0 + 9 * 3600)
    check("到上限必须回", j["decision"] == "speak", str(j))
    check("理由报出次数", "上限" in j["reason"], j["reason"])
    print(f"  变量：holds_today={j['budget']['holds_today']} cap={j['budget']['cap']} reason={j['reason']}\n")

    print("S10 闸门·承诺到期不能吞")
    reset(tmp)
    j = mod.judge(surface="reactive", is_group=True, sender_is_owner=False, at_me=False,
                  forced_kind="commitment")
    check("承诺到期强制说", j["decision"] == "speak" and j["forced"], str(j))
    print(f"  变量：reason={j['reason']}\n")

    # ---------- S11 连续沉默提示 ----------
    print("S11 连续 4 次沉默 → 给提示（不硬拦）")
    reset(tmp)
    for i in range(4):
        mod.record_decision("hold", surface="proactive", why=f"连吞{i + 1}", ts=t0 + i * 1800)
    j = mod.judge(surface="proactive", ts=t0 + 4 * 1800)
    check("仍然放行（不硬拦）", j["decision"] == "hold", str(j))
    check("带一句提示", bool(j.get("nudge")), str(j.get("nudge")))
    print(f"  变量：consec_holds={j['budget']['consec_holds']} nudge={j['nudge'][:24]}…\n")

    # ---------- S12 拦截链路 ----------
    print("S12 honor_hold：工具信号 → chain 清空 → 发送阶段会跳过")
    reset(tmp)
    ev = FakeEvent("好，那我先睡了。", extra={"_shihai_hold": {"why": "困了，不想再聊", "surface": "reactive"}})
    info = mod.honor_hold(ev)
    check("识别为沉默", info["held"] and info["from"] == "tool", str(info))
    check("chain 真的空了", len(ev.get_result().chain) == 0, str(len(ev.get_result().chain)))
    # 复刻 ResultDecorateStage 的判据：result is None or not result.chain → 直接返回
    skipped = (ev.get_result() is None) or (not ev.get_result().chain)
    check("按框架判据确实会被跳过发送", skipped)
    check("理由落盘", info["why"] == "困了，不想再聊", info["why"])
    check("decisions 追加 1 行", len(mod.today_counts()) == 4 and
          mod.today_counts()["hold"] == 1, str(mod.today_counts()))
    print(f"  变量：held={info['held']} from={info['from']} chain_len={len(ev.get_result().chain)} "
          f"today={mod.today_counts()}\n")

    print("S13 honor_hold：标记兜底（工具没调成也能沉默）")
    reset(tmp)
    ev = FakeEvent("其实我也不太想说[[SILENT]]")
    info = mod.honor_hold(ev)
    check("识别为沉默", info["held"] and info["from"] == "sentinel", str(info))
    check("chain 清空", len(ev.get_result().chain) == 0)
    check("标记外的话当作理由", info["why"] == "其实我也不太想说", info["why"])
    print(f"  变量：why={info['why']} decisions={mod.today_counts()}\n")

    print("S14 honor_hold：没有信号 → 一个字都不动")
    reset(tmp)
    ev = FakeEvent("今晚风挺大的。")
    info = mod.honor_hold(ev)
    check("不拦", not info["held"])
    check("chain 原样", len(ev.get_result().chain) == 1 and ev.get_result().chain[0].text == "今晚风挺大的。")
    check("没有多记一行决定", mod.today_counts()["hold"] == 0, str(mod.today_counts()))
    print(f"  变量：held={info['held']} text={ev.get_result().chain[0].text!r}\n")

    # ---------- S15 唯一写入方守卫 ----------
    print("S15 静态守卫：全仓只有 will.py 能写 will_state.json")
    off = mod.guard_unique_writer(PLUGIN)
    check("没有第二个写入方", off == [], str(off))
    # main.py 里允许出现这个文件名（注释、守卫说明），但只能是注释；不能是写动作。
    bad_mentions = []
    for py in PLUGIN.rglob("*.py"):
        if py == WILL_PY or py == Path(__file__).resolve():
            continue
        if py.name.startswith("main.py.bak") or ".bak_" in py.name:
            continue
        for i, ln in enumerate(py.read_text(encoding="utf-8", errors="ignore").splitlines(), 1):
            if "will_state.json" in ln and not ln.strip().startswith("#"):
                bad_mentions.append(f"{py.name}:{i}: {ln.strip()[:50]}")
    check("其它文件里的提及只是注释，没有写动作", bad_mentions == [], str(bad_mentions))
    print(f"  变量：offenders={off} 非注释提及={bad_mentions}\n")

    # ---------- S16 接线检查 ----------
    print("S16 接线检查（main.py 里该挂的钩子/工具都在）")
    src = MAIN_PY.read_text(encoding="utf-8", errors="ignore")
    need = ['@filter.llm_tool("fill_self")', '@filter.llm_tool("self_gate")',
            "async def honor_self_hold", "will_mod.honor_hold(event)",
            "will_mod.render_block()", "will_mod.judge(", "will_mod.silent_only(",
            '@filter.command("意愿"', "will_mod.record_decision(",
            "from .modules import will as will_mod"]
    for token in need:
        check(f"存在 {token}", token in src)
    # 静默钩子必须排在拆泡之前：否则先拆泡成 extra_bubbles，再清 chain 也拦不住补发
    idx_hold = src.index("async def honor_self_hold")
    idx_split = src.index("async def split_result_bubbles")
    idx_quote = src.index("async def quote_when_referring")
    check("honor_self_hold 在拆泡/引用之前", idx_hold < idx_split and idx_hold < idx_quote,
          f"hold={idx_hold} split={idx_split} quote={idx_quote}")

    print("\n" + "=" * 60)
    if FAILS:
        print(f"失败 {len(FAILS)} 项：")
        for f in FAILS:
            print("  · " + f)
        return 1
    print("全部通过。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
