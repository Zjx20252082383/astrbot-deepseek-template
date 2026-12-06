"""D5/D6 接线静态核验 + 决策链仿真（只读，不改任何文件）。

A. 源码纪律：只看字符串常量与 docstring，不看注释——注释里写历史教训是允许的。
B. 决策链仿真：用真实注册表把 send_group_msg 的判断顺序走一遍。
"""

import ast
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
PLUG = os.path.join(ROOT, "data", "plugins", "astrbot_plugin_shihai_behavior")
sys.path.insert(0, PLUG)

from scene_registry import load_registry, render_label  # noqa: E402
from scene_registry import render_list, resolve  # noqa: E402
from audience_gate import gate  # noqa: E402

MAIN = os.path.join(PLUG, "main.py")
REG = os.path.join(ROOT, "data", "plugin_data", "shihai", "group_scenes.json")

PASS, FAIL = [], []


def check(cond, msg):
    (PASS if cond else FAIL).append(msg)


def strings_of(path, name):
    """函数体内所有字符串常量 + docstring，不含注释。"""
    src = open(path, encoding="utf-8").read()
    tree = ast.parse(src)
    for n in ast.walk(tree):
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == name:
            consts = [c.value for c in ast.walk(n)
                      if isinstance(c, ast.Constant) and isinstance(c.value, str)]
            return consts, ast.get_source_segment(src, n) or ""
    return [], ""


BAN = ("场景1", "场景2", "软创赛实验场景", "另外两个群")


def part_a():
    consts, src = strings_of(MAIN, "send_group_msg")
    check(bool(src), "A0 找到 send_group_msg")
    joined = "\n".join(consts)
    for token in BAN:
        check(token not in joined, "A1 字符串与 docstring 里没有硬编码「%s」" % token)
    body = src
    check("sbp_resolve(" in body, "A2 目的地走 scene_resolve")
    check("sbp_render_list(" in body, "A3 解析失败贴注册表清单")
    check("sbp_gate(" in body, "A4 受话人闸门走 audience_gate")
    check("_sbp_audit(" in body, "A5 有出口审计")
    check("_sbp_ban_names()" in body, "A6 黑名单动态生成")
    check("resolve_group_target(" not in body, "A7 旧解析器不再被调用")
    check("_PRIVATE_AUDIENCE_RE" not in body, "A8 旧单条正则退役")
    check("_BAN_NAMES" not in body, "A9 旧硬编码黑名单已删")
    check("self.GROUP_MSG_WHITELIST[gid]" not in body, "A10 冷却文案不再查白名单表")
    check("self._group_label(gid)" in body, "A11 回执统一走 _group_label")

    label_consts, label_src = strings_of(MAIN, "_group_label")
    check("render_label(" in label_src, "A12 _group_label 读注册表")
    check(all("软创赛实验场景" not in c for c in label_consts), "A13 _group_label 无旧群名")

    for fn in ("_sbp_registry", "_sbp_audit", "_sbp_ban_names"):
        _, seg = strings_of(MAIN, fn)
        check(bool(seg), "A14 方法 %s 已落盘" % fn)

    # 白名单常量（仅作注册表读失败时的兜底）不该再挂旧名
    wl_consts, _ = strings_of(MAIN, "get_group_msg_whitelist")
    src_all = open(MAIN, encoding="utf-8").read()
    wl_idx = src_all.find("GROUP_MSG_WHITELIST = {")
    wl_block = src_all[wl_idx:wl_idx + 200] if wl_idx >= 0 else ""
    check("软创赛实验场景" not in wl_block, "A15 白名单常量已换新名")


def simulate(raw, text, R, ban_extra):
    """照 send_group_msg 的顺序走一遍，返回 (出口, 值)。"""
    res = resolve(raw, R)
    if not res.get("ok"):
        return "list", res.get("reason")
    gid = res["id"]
    size = int(((R.get("scenes") or {}).get(gid) or {}).get("size") or 2)
    g = gate(text, "group", size)
    if not g.get("ok"):
        return "gate", g.get("code")
    if any(n and n in text for n in ban_extra):
        return "ban", None
    return "send", (gid, render_label(R, gid))


def ban_names(R):
    nick = set()
    for S in (R.get("scenes") or {}).values():
        for v in (S.get("member_names") or {}).values():
            nick.add(str(v))
    base = ["（本人）", "（家人A）", "（家人B）"]
    try:
        P = json.loads(open(os.path.join(ROOT, "data", "plugin_data", "shihai",
                                         "known_people_learned.json"),
                            encoding="utf-8").read())
        for _q, v in P.items():
            if isinstance(v, dict):
                for n in (v.get("names") or []):
                    if n and n not in nick:
                        base.append(n)
    except Exception:  # noqa: BLE001
        pass
    return base


def part_b():
    R = load_registry(REG)
    check(len(R.get("scenes") or {}) == 3, "B0 注册表 3 个群")
    ban = ban_names(R)
    # 群昵称「燏」「Echo」是公开称呼，不该进黑名单
    check("燏" not in ban and "Echo" not in ban, "B1 群昵称不被误拦")

    cases = [
        ("家人群", "姐姐今天回不回来吃饭", "send", "900000001"),
        ("900000001", "弟弟作业写完没", "send", "900000001"),
        ("姐弟群", "晚饭吃什么", "send", "900000001"),
        ("软创赛2027", "方案我改了一版，晚点发群里", "send", "900000002"),
        ("软创赛实验场景1", "这周的进度对一下", "send", "900000002"),
        ("队员群", "明天几点碰", "send", "900000002"),
        ("场景3", "大家好，我是小满", "send", "900000003"),
        ("900000003", "在的", "send", "900000003"),
        ("场景2", "在吗", "list", None),
        ("场景1", "在吗", "list", None),
        ("家里人", "在吗", "list", None),
        ("", "在吗", "list", None),
        ("家人群", "鑫鑫刚跟我说（家人B）明天来", "ban", None),
        ("家人群", "你刚才是不是没看见我说话", "gate", None),
        ("软创赛2027", "我想你了", "gate", None),
    ]
    for raw, text, want_out, want_gid in cases:
        out, val = simulate(raw, text, R, ban)
        if out == "send":
            gid, label = val
            ok = (want_out == "send" and gid == want_gid)
            shown = "%s → %s" % (gid, label)
        else:
            ok = (out == want_out)
            shown = str(val)
        msg = "B2 [%s] [%s] → %s（%s）" % (raw or "空", text[:10], out, shown)
        check(ok, msg)
        if not ok:
            FAIL.append("B2 期望 %s/%s，实得 %s/%s" % (want_out, want_gid, out, shown))

    for bad in ("场景1", "场景2", "编号1", "第二个群"):
        check(not resolve(bad, R).get("ok"), "B3 旧编号「%s」弃权" % bad)

    lst = render_list(R)
    check("家人群（900000001）" in lst, "B4 清单含家人群真名")
    check("软创赛2027（900000002）" in lst, "B5 清单含软创赛2027真名")
    for token in ("场景1", "场景2", "软创赛实验场景", "另外两个群"):
        check(token not in lst, "B6 清单里没有「%s」" % token)

    check(render_label(R, "900000001") == "家人群（900000001）", "B7 渲染＝名（号）")
    check(render_label(R, "999999999") == "未知群（999999999）", "B8 未登记群不冒充")


def main():
    part_a()
    part_b()
    print("=" * 64)
    for p in PASS:
        print("  PASS " + p)
    for f in FAIL:
        print("  FAIL " + f)
    print("=" * 64)
    print("合计 %d 项：PASS %d / FAIL %d" % (len(PASS) + len(FAIL), len(PASS), len(FAIL)))
    if not FAIL:
        print("可以接线（无硬失败）")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
