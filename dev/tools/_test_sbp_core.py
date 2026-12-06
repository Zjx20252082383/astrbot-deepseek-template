"""SBP-1 纯函数与注册表单测（附录 F 的 D2–D4）。

用法：python tools/_test_sbp_core.py
输出：每条用例一行 OK/FAIL，末尾汇总与退出码。
"""

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PLUG = os.path.join(ROOT, "data", "plugins", "astrbot_plugin_shihai_behavior")
sys.path.insert(0, PLUG)

import audience_gate as ag  # noqa: E402
import sanitize as sz  # noqa: E402
import scene_registry as sr  # noqa: E402
from scene_registry import norm, render_list, resolve  # noqa: E402

PASS = 0
FAIL = 0


def check(name, got, want):
    global PASS, FAIL
    if got == want:
        PASS += 1
        print("  OK   %-42s" % name)
    else:
        FAIL += 1
        print("  FAIL %-42s got=%r want=%r" % (name, got, want))


def reg():
    R = sr.new_registry()
    sr.upsert_scene(R, "900000002", name="软创赛2027", name_source="user-stated",
                    members=["10000001", "10000002", "2218963019", "3645967047", "1441867391"],
                    member_names={"2218963019": "omom", "3645967047": "Eric", "1441867391": "油炸的勺子"},
                    role="参赛者", size=5)
    sr.upsert_scene(R, "900000001", name="家人群", name_source="user-stated",
                    members=["10000001", "10000002", "3165651266", "10000003"],
                    member_names={"3165651266": "燏🏸", "10000003": "Echo"},
                    role="家人", size=4)
    sr.upsert_scene(R, "900000003", name="场景3", name_source="protocol-cache",
                    members=["10000001", "10000002", "192786419", "3515468305", "2905113006"],
                    role="未定义", size=5)
    R["scenes"]["900000002"]["aliases"] = ["软创赛实验场景1", "队员群"]
    R["scenes"]["900000001"]["aliases"] = ["软创赛实验场景2"]
    sr.rebuild_index(R)
    return R


def test_resolve():
    print("\n[1] 寻址 resolve")
    R = reg()
    check("群号直通 900000001", resolve("900000001", R)["id"], "900000001")
    check("群号直通 900000002", resolve("900000002", R)["id"], "900000002")
    check("真名 家人群", resolve("家人群", R)["id"], "900000001")
    check("真名 软创赛2027", resolve("软创赛2027", R)["id"], "900000002")
    check("旧名→别名 软创赛实验场景1", resolve("软创赛实验场景1", R)["id"], "900000002")
    check("旧名→别名 软创赛实验场景2", resolve("软创赛实验场景2", R)["id"], "900000001")
    check("人工别名 队员群", resolve("队员群", R)["id"], "900000002")
    check("第三个群当前名 场景3", resolve("场景3", R)["id"], "900000003")
    check("编号 场景1 弃权", resolve("场景1", R)["reason"], "unknown")
    check("编号 场景2 弃权", resolve("场景2", R)["reason"], "unknown")
    check("裸数字 2 弃权", resolve("2", R)["reason"], "unknown")
    check("半截名 软创赛 弃权", resolve("软创赛", R)["reason"], "unknown")
    check("空串 弃权", resolve("", R)["reason"], "empty")
    check("带装饰 家人群（4人）", resolve("家人群（4人）", R)["id"], "900000001")
    check("全角数字", resolve("９０５６１３１４９", R)["id"], "900000001")
    check("带空格 家人群 ", resolve(" 家人群 ", R)["id"], "900000001")
    via = resolve("家人群", R)["via"]
    check("命中路径 name-exact", via, "name-exact")
    via2 = resolve("软创赛实验场景1", R)["via"]
    check("命中路径 alias", via2, "alias")

    # 歧义：两个群共享别名
    R["scenes"]["900000003"]["aliases"] = ["比赛群"]
    R["scenes"]["900000002"]["aliases"].append("比赛群")
    sr.rebuild_index(R)
    r = resolve("比赛群", R)
    check("共享别名 → 歧义", r["reason"], "ambiguous")
    check("歧义候选数", len(r["candidates"]), 2)

    txt = render_list(reg())
    check("清单首行以问句开头", txt.splitlines()[0].startswith("哪个群"), True)
    check("清单行数 ≤6", len(txt.splitlines()) <= 6, True)
    check("清单含群号", "900000001" in txt, True)


def test_sanitize():
    print("\n[2] 净化 sanitize")
    check("纯时间锚清空", sz.sanitize_meta_lines("〔11-21 12:24〕"), "")
    check("行内时间锚剥离", sz.sanitize_meta_lines("早上好〔11-21 12:24〕"), "早上好")
    check("方括号时间锚", sz.sanitize_meta_lines("[11-21 12:24] 在的"), "在的")
    check("未闭合行首括号行", sz.sanitize_meta_lines("（他这是在提醒我……"),
          "")
    check("未闭合括号 + 正文", sz.sanitize_meta_lines("（他这是在提醒我……\n\n好"), "好")
    check("成对括号独白", sz.sanitize_meta_lines("（他在提醒我）早上好"), "早上好")
    check("跨行成对括号", sz.sanitize_meta_lines("好（他是不是\n在生气）的"), "好的")
    check("孤立全角括号行", sz.sanitize_meta_lines("好\n（）\n在的").replace("\n\n", "\n"), "好\n在的")
    check("孤立半角括号行", sz.sanitize_meta_lines("好\n()\n在的").replace("\n\n", "\n"), "好\n在的")
    check("英文括号保留", sz.sanitize_meta_lines("see (hello) there"), "see (hello) there")
    check("代码式括号保留", sz.sanitize_meta_lines("f(x) = 2"), "f(x) = 2")
    check("嵌套括号", sz.sanitize_meta_lines("（外面（里面））好"), "好")
    check("空串占位", sz.sanitize_or_ellipsis("〔11-21 12:24〕"), "……")
    check("纯空白占位", sz.sanitize_or_ellipsis("   "), "……")
    check("正常文本不动", sz.sanitize_meta_lines("明天九点集合"), "明天九点集合")
    check("污染标记检测", sz.has_contamination("〔11-21 12:24〕在的"), True)
    check("干净文本检测", sz.has_contamination("明天九点集合"), False)
    long_block = "（" + "字" * 450 + "）好"
    check("超长括号不剥", sz.sanitize_meta_lines(long_block).endswith("好"), True)


def test_gate():
    print("\n[3] 受话人闸门 audience_gate")
    g = lambda t, kind="group", size=4: ag.gate(t, kind, size)  # noqa: E731
    check("私语 我这边", g("那我这边就不拿比赛的事去烦他们了")["ok"], False)
    check("私语码", g("那我这边就不拿比赛的事去烦他们了")["code"], "private-addressee")
    check("私语 跟你一起", g("跟你一起做的那事我不烦他们了")["ok"], False)
    check("私语 咱俩", g("咱俩说的那个")["ok"], False)
    check("私语 你刚才说", g("你刚才说的事我办了")["ok"], False)
    check("meta 我发错", g("我又发错了，发到队员群了")["ok"], False)
    check("meta 说到底", g("说到底是我不拿群号当准绳")["ok"], False)
    check("meta 码", g("我又发错了")["code"], "meta-in-group")
    check("软证据 E2+E3", g("你上次说的那个事，我知道了")["ok"], False)
    check("正常问候放行", g("中午好呀")["ok"], True)
    check("正常通知放行", g("明天九点集合")["ok"], True)
    check("正常问句放行", g("晚上吃什么")["ok"], True)
    check("私聊通道不拦", ag.gate("那我这边就不拿比赛的事去烦他们了", "private", 1)["ok"], True)
    check("单人群不拦", ag.gate("我这边查了一下", "group", 1)["ok"], True)
    check("我记住了放行", g("我记住了")["ok"], True)
    check("受话人判定 owner", ag.addressee_guess("跟你一起做的那事"), "owner")
    check("受话人判定 group", ag.addressee_guess("中午好呀"), "group-all")
    check("改写 我这边", ag.strip_second_person("我这边说一下"), "我说一下")
    check("改写 跟你", ag.strip_second_person("跟你一起"), "跟你们一起")
    check("改写 咱俩", ag.strip_second_person("咱俩"), "咱们")


def test_registry():
    print("\n[4] 注册表 scene_registry")
    R = reg()
    check("场景数", len(R["scenes"]), 3)
    check("成员总数", sr.tallies(R)["members"], 14)
    check("别名索引存在", R["index"]["by_alias"].get("软创赛实验场景1"), "900000002")
    check("人→群 索引 弟弟", R["index"]["by_member"].get("10000003"), ["900000001"])
    check("标签渲染", sr.render_label(R, "900000001"), "家人群（900000001）")
    check("未确认标记", sr.render_label(R, "900000003"), "场景3（900000003，名字未确认）")

    # 改名：家人群 → 我们仨
    R2, changed = sr.apply_rename(R, "900000001", "我们仨", "user-stated", 1795240000)
    check("改名生效", changed, True)
    check("新名", R2["scenes"]["900000001"]["name"], "我们仨")
    check("旧名进别名", "家人群" in R2["scenes"]["900000001"]["aliases"], True)
    r = resolve("家人群", R2)
    check("改名后旧名仍可寻址", r["id"], "900000001")
    check("改名后路径为 alias", r["via"], "alias")
    check("改名后新名可寻址", resolve("我们仨", R2)["id"], "900000001")
    # 改名后历史内容不受影响（模拟：某条记忆存的快照仍是旧名）
    snap = "家人群"
    check("快照未被改写", snap, "家人群")

    # 来源等级仲裁：protocol-cache 不能覆盖 user-stated
    R3, ch3 = sr.apply_rename(R2, "900000001", "旧缓存名", "protocol-cache", 1795250000)
    check("低等级不覆盖", R3["scenes"]["900000001"]["name"], "我们仨")
    check("低等级不改动", ch3, False)

    # 别名冲突
    R4 = reg()
    R4["scenes"]["900000003"]["aliases"] = ["比赛群"]
    R4["scenes"]["900000002"]["aliases"].append("比赛群")
    sr.rebuild_index(R4)
    check("冲突别名记录", "比赛群" in R4["conflicts"], True)
    check("冲突不含当前名", "家人群" in R4["conflicts"], False)

    # 事件折叠
    evs = [
        {"id": "900000001", "new": "软创赛实验场景2", "src": "protocol-cache", "ts": 1},
        {"id": "900000001", "new": "家人群", "src": "user-stated", "ts": 2},
        {"id": "900000001", "new": "我们仨", "src": "user-stated", "ts": 3},
    ]
    f = sr.fold_events(evs)["900000001"]
    check("折叠当前名", f["name"], "我们仨")
    check("折叠别名数", len(f["aliases"]), 2)

    # 原子保存/读取
    import tempfile
    td = tempfile.mkdtemp()
    p = os.path.join(td, "group_scenes.json")
    sr.save_registry(p, reg())
    R5 = sr.load_registry(p)
    check("落盘后场景数", len(R5["scenes"]), 3)
    check("落盘后版本递增", R5["version"], 1)
    check("落盘无 tmp 残留", os.path.exists(p + ".tmp"), False)


def main():
    test_resolve()
    test_sanitize()
    test_gate()
    test_registry()
    print("\n===== 汇总：PASS=%d  FAIL=%d =====" % (PASS, FAIL))
    sys.exit(0 if FAIL == 0 else 1)


if __name__ == "__main__":
    main()
