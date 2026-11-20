"""重启前自检：任何一项不通过 → 退出码 1 → 不许重启。

覆盖三层：
  A 承诺正则（16 条用例，含"记得"窄正向与反诘挡板）
  B 情绪档位滞回（阈值抖动不应换档）
  C 不变量（Q 钳制、冷启动热身、锚点常驻 will、配置终态、日志可解析）

用法：
    python selfcheck.py            # 全部跑一遍
    python selfcheck.py --quiet    # 只打结果与失败项
退出码：0 = 全部通过，1 = 有失败项。
"""

from __future__ import annotations

import io
import json
import os
import sys
import time

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

ROOT = r"E:\Users\zjx\Desktop\deepseek接QQ小号"
SH = os.path.join(ROOT, "data", "plugins", "astrbot_plugin_shihai")
BH = os.path.join(ROOT, "data", "plugins", "astrbot_plugin_shihai_behavior")
PS = os.path.join(ROOT, "data", "plugins", "astrbot_plugin_shihai_psyche")
PD = os.path.join(ROOT, "data", "plugin_data", "shihai")

for p in (SH, BH, PS):
    if p not in sys.path:
        sys.path.insert(0, p)

FAILS: list[tuple[str, str]] = []
QUIET = "--quiet" in sys.argv
CHECKS: list[tuple[str, callable]] = []  # 注册后按定义顺序执行，不在 import 期跑


def check(name: str):
    def deco(fn):
        CHECKS.append((name, fn))
        return fn
    return deco


# ---------------------------------------------------------------- A 承诺正则
@check("A 承诺正则 16 条用例")
def _promise_regex():
    from mind.graph import _PROMISE_RX, _FAKE_PROMISE_RX

    def is_promise(text: str) -> bool:
        return bool(_PROMISE_RX.search(text)) and not _FAKE_PROMISE_RX.search(text)

    # (文本, 期望是否算承诺, 备注)
    cases = [
        # 正向：真的在答应一件事
        ("记得帮我交电费", True, "记得+帮"),
        ("记得提醒我七点", True, "记得+提醒"),
        ("记得看那个视频", True, "记得+看"),
        ("别忘了带伞", True, "别忘了+带"),
        ("不要忘记交作业", True, "不要忘记+交"),
        ("记得问我一下进度", True, "记得+问，且不被'你问我'挡"),
        ("说好的语音什么时候发", True, "说好"),
        ("下周三晚上一起听", True, "周X+时间词"),
        ("明天见", True, "明天"),
        # 反向：疑问、反诘、指代不明
        ("你记得什么事？又断片了？", False, "疑问句（本月事故原句）"),
        ("你问我记不记得那件事", False, "对方在问，不是她在承诺"),
        ("我记得你说过那句话", False, "回忆陈述"),
        ("记得吗", False, "反诘"),
        ("不是说好了吗", False, "反诘责备"),
        ("你怎么还这样", False, "责备"),
        ("今天周三上课", False, "周三后面不是时间/提醒词"),
    ]
    bad = []
    for text, want, note in cases:
        got = is_promise(text)
        if got != want:
            bad.append(f"{text!r} → {got}（期望 {want}，{note}）")
    assert not bad, f"{len(bad)}/{len(cases)} 条不符：" + "；".join(bad)


# ---------------------------------------------------------------- B 档位滞回
@check("B 档位滞回：0.019/0.021 不换档")
def _level_hysteresis():
    import behavior.intent as I

    I._LEVEL_CACHE.clear()
    seq = [0.021, 0.019, 0.021, 0.019, 0.021, 0.019]
    levels = [I._affect_level(v, key="selftest") for v in seq]
    assert len(set(levels)) == 1, f"阈值附近抖动换档：{levels}"

    # 持续下跌到 0.014 以下才允许落回平静
    I._LEVEL_CACHE.clear()
    seq2 = [0.021, 0.019, 0.017, 0.0155, 0.014, 0.012]
    levels2 = [I._affect_level(v, key="selftest2") for v in seq2]
    assert levels2[0] == "微起", f"起点档位错：{levels2}"
    assert levels2[-1] == "平静", f"跌破 0.014 仍停在 {levels2[-1]}：{levels2}"
    assert levels2[3] == "微起", f"0.0155 不应已降档：{levels2}"

    # 无 key 时退化为纯阈值判定（不能有状态）
    assert I._affect_level(0.01) == "平静"
    assert I._affect_level(0.03) == "微起"
    assert I._affect_level(0.10) == "明显"
    assert I._affect_level(0.30) == "强烈"


# ---------------------------------------------------------------- C 不变量
@check("C1 Q 表恒在上界内（含回漂）")
def _q_bound():
    from mind.state import MindState
    from mind.adapt import AdaptEngine

    st = MindState(os.path.join(PD, "mind_state.json"))
    ad = AdaptEngine()
    for act in ("sing_cover", "promise_followup", "chat_followup"):
        for _ in range(30):
            ad.q_update(st, act, True, 1.0)
        assert all(-0.2 <= float(v) <= 0.2 for v in st.q_table.values()), \
            f"Q 越界：{st.q_table}"
    # 回漂不能把值抬起来
    before = dict(st.q_table)
    ad.q_update(st, "", True, 1.0)  # 空 action 应直接 return
    assert st.q_table == before, "空 action 竟然改动了 Q 表"


@check("C2 冷启动热身：warm=0 时全体 ctx 相等")
def _phi_warm():
    import json as _json
    import behavior.policy as P

    st = __import__("mind.state", fromlist=["MindState"]).MindState(
        os.path.join(PD, "mind_state.json"))
    behaviors = _json.load(open(os.path.join(BH, "behaviors.json"),
                                encoding="utf-8"))["behaviors"]
    pol = P.PolicyEngine(beta=0.8)
    snap = st.snapshot()
    kinds = ["promise", "revisit", "will"]
    caps = {"qzone", "draw", "ai_cover"}

    pol.select(snap, behaviors, kinds, caps, bonus={}, phi_warm=0.0)
    rows = pol.last_debug.get("candidates", [])
    assert rows, "warm=0 时没有候选，快照没写出来"
    ctxs = {r["ctx_term"] for r in rows}
    assert len(ctxs) == 1, f"warm=0 时 ctx 应当全等，实测 {ctxs}"
    assert all(r["q_term"] == 0.0 for r in rows), \
        f"warm=0 时 q 应当被缩放为 0，实测 {[r['q_term'] for r in rows]}"

    pol.select(snap, behaviors, kinds, caps, bonus={}, phi_warm=1.0)
    rows1 = pol.last_debug.get("candidates", [])
    ctxs1 = {r["ctx_term"] for r in rows1}
    assert len(ctxs1) > 1, f"warm=1 时 ctx 应当分化，实测 {ctxs1}"
    assert pol.last_debug["phi_warm_at_select"] == 1.0
    assert 0 <= pol.last_debug["tie_top"] <= len(rows1)


@check("C3 锚点常驻 will，事件锚点限流")
def _anchors():
    from mind.graph import MemoryGraph

    g = MemoryGraph(os.path.join(PD, "shihai_graph.json"))
    cs = g.anchor_candidates(time.time())
    kinds = [c["kind"] for c in cs]
    assert kinds and kinds[-1] == "will", f"末尾不是 will：{kinds}"
    assert kinds.count("promise") <= 2, f"promise 超过 2 条：{kinds}"
    assert kinds.count("revisit") <= 1, f"revisit 超过 1 条：{kinds}"


@check("C4 配置终态：7 个主动行为可用，recall_share 关闭")
def _config():
    cfg = json.load(open(os.path.join(BH, "behaviors.json"), encoding="utf-8"))
    rows = [b for b in cfg["behaviors"] if b.get("proactive")]
    on = [b["id"] for b in rows if b.get("enabled", True)]
    off = [b["id"] for b in rows if not b.get("enabled", True)]
    # recall_share 保留在配置里但关闭，所以 proactive 共 8 条、可用 7 条
    assert len(on) == 7, f"可用主动行为不是 7 个：{on}"
    assert off == ["recall_share"], f"关闭项应当只有 recall_share，实测 {off}"


@check("C5 行为日志可解析（重启后恢复出场时刻用）")
def _log_parseable():
    path = os.path.join(PD, "evolution_log.jsonl")
    if not os.path.exists(path):
        return  # 没日志不算失败
    n = bad = 0
    last_ts = 0.0
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            n += 1
            try:
                row = json.loads(line)
            except Exception:
                bad += 1
                continue
            if row.get("event") == "send":
                last_ts = max(last_ts, float(row.get("ts", 0.0)))
    assert bad == 0, f"{bad}/{n} 行不是合法 JSON"
    assert last_ts > 0, "没有任何 send 事件，恢复函数会拿到空记录"


@check("C6 意图包用档位词，不出现百分比")
def _intent_pkg():
    import behavior.intent as I
    from mind.state import MindState

    st = MindState(os.path.join(PD, "mind_state.json"))
    pkg = I.assemble(st.snapshot(), "主动关心", {"id": "proactive_chat"}, None)
    text = I.format(pkg)
    assert "此刻情绪" in text, text[:80]
    assert "%" not in text.split("此刻情绪")[1].split("\n")[0], \
        f"情绪行还在用百分比：{text.split(chr(10))[2]}"
    assert pkg["E_t"]["level"] in ("平静", "微起", "明显", "强烈")


@check("C7 语料目录里没有残留的 *.bak 被当成模块加载")
def _bak_not_loaded():
    for d in (os.path.join(SH, "mind"), os.path.join(BH, "behavior")):
        for fn in os.listdir(d):
            if fn.endswith(".py") and ".bak" in fn:
                raise AssertionError(f"{d} 下有可被 import 的备份：{fn}")


@check("C8 大五五维都不是死线（极端值之间必须产生差异）")
def _bigfive_landing():
    from mind.ego import EgoRegulator
    from mind.urge import UrgeEngine
    from mind.emotion import EmotionField
    from psyche.profile import defense_style_desc

    # O：源码必须是绝对映射，不能是 1+(O-ref) 这种"出厂值恒 1"的写法
    src = open(os.path.join(BH, "modules", "memory.py"), encoding="utf-8").read()
    assert "0.5 + 1.2 * _o" in src, \
        "ψ_O 的检索宽度不是绝对映射（疑似回到 1+(O-ref) 的死写法）"
    assert "1.0 + (_o - 0.55)" not in src, \
        "ψ_O 又用回了以出厂值为锚的增量——该写法出厂值下乘数恒为 1.0"

    # C：强负反馈分支下两端必须有差异（正常路径恒 1.0 是设计如此，不算死线）
    def c_r(psi_c):
        return EgoRegulator().release_permission(
            u=1.6, fire_threshold=2.1, urge_ceiling=3.0, conflict_flag=False,
            r_feedback=0.1, streak=0, psi_N=0.35, r_top1=1.0,
            anchor_kind="recent", psi_C=psi_c)
    assert abs(c_r(0.95) - c_r(0.20)) > 0.05, \
        f"ψ_C 在抑制档上没有可观测差异：{c_r(0.20):.3f} vs {c_r(0.95):.3f}"

    # E：累积速率差异
    def e_u(psi_e):
        ue = UrgeEngine(psi_ref={"E": psi_e, "N": 0.35})
        u = 1.0
        for _ in range(6):
            u = ue.step(u, {"love": 0.03, "happy": 0.01}, 1.0, 15, 0.5)
        return u
    assert abs(e_u(0.95) - e_u(0.20)) > 0.2, \
        f"ψ_E 不影响累积速率：{e_u(0.20):.3f} vs {e_u(0.95):.3f}"

    # A：防御风格必须随 A 跨线改变
    psi_lo = {"O": 0.55, "C": 0.45, "E": 0.6, "A": 0.2, "N": 0.35}
    psi_hi = dict(psi_lo, A=0.9)
    assert defense_style_desc("auto", psi_lo) != defense_style_desc("auto", psi_hi), \
        "ψ_A 不改变防御风格"

    # N：τ_fear 必须随 N 变化
    assert abs(EmotionField(psi={"N": 0.95}).tau_eff("fear")
               - EmotionField(psi={"N": 0.20}).tau_eff("fear")) > 1.0, \
        "ψ_N 不影响 fear 的弛豫时间"


@check("C9 关系档位由 psi.A 与 g_relation 合成，不写死")
def _relation_band():
    import behavior.intent as I

    # 1) 源码必须是合成公式，不是常数
    intent_src = open(os.path.join(BH, "behavior", "intent.py"), encoding="utf-8").read()
    assert "0.5 * _a + 0.5 * _gr" in intent_src, \
        "closeness 不是 psi.A 与 g_relation 的合成（被改回常数了？）"
    assert "_REL_BANDS" in intent_src, "缺关系档位表"

    # 2) 四档必须真的分得开
    labels = {I._relation_band(v)[0] for v in (0.10, 0.50, 0.70, 0.90)}
    assert len(labels) == 4, f"档位没有分成四档：{sorted(labels)}"

    # 3) 两端边界
    lo = I._relation_band(0.20)
    hi = I._relation_band(0.95)
    assert lo[0] == "还远", f"0.20 应落在还远，实际 {lo[0]}"
    assert hi[0] == "很近", f"0.95 应落在很近，实际 {hi[0]}"

    # 4) 出厂值（A=0.70、g_relation=0.55）不能直接顶格
    factory = I._relation_band(0.5 * 0.70 + 0.5 * 0.55)
    assert factory[0] in ("亲近", "有点距离"), f"出厂值直接落在 {factory[0]}"

    # 5) 意图包必须真的输出这一行，且极值会换档
    hi_pkg = I.assemble({"e": {"happy": 0.01}, "psi": {"A": 0.95},
                         "goals": {"g_relation": 0.95}}, "被动应答")
    lo_pkg = I.assemble({"e": {"happy": 0.01}, "psi": {"A": 0.05},
                         "goals": {"g_relation": 0.05}}, "被动应答")
    assert "此刻关系" in I.format(hi_pkg), "意图包没输出关系行"
    assert hi_pkg["R_t"]["band"] != lo_pkg["R_t"]["band"], \
        "psi.A 与 g_relation 从 0.95 掉到 0.05，关系档位没变"

    # 6) 字段缺失不能抛异常（意图包挂了会打断整轮对话）
    I.format(I.assemble({"e": {"happy": 0.01}}, "被动应答"))


def main() -> int:
    print("=" * 60)
    print("识海 重启前自检")
    print("=" * 60)
    print(f"项目 {ROOT}")
    print(f"时间 {time.strftime('%Y-%m-%d %H:%M:%S')}\n")

    for name, fn in CHECKS:
        try:
            fn()
            if not QUIET:
                print(f"  PASS  {name}")
        except AssertionError as e:
            FAILS.append((name, str(e) or "断言失败"))
            print(f"  FAIL  {name}\n        {e}")
        except Exception as e:  # noqa: BLE001
            FAILS.append((name, f"{type(e).__name__}: {e}"))
            print(f"  ERR   {name}\n        {type(e).__name__}: {e}")

    print()
    if FAILS:
        print(f"结果：FAIL（{len(FAILS)} 项未通过）—— 禁止重启")
        for name, why in FAILS:
            print(f"  · {name}：{why}")
        return 1
    print("结果：PASS —— 可以进入重启流程")
    return 0


if __name__ == "__main__":
    sys.exit(main())
