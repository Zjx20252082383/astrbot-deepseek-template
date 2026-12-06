"""双写验证：只读，不改任何数据，不打开入口。

背景
----
`memory.py:674-681` 的群聊双写（同一句话同时落 `group:<群号>` 和 `qq:<发言人>`）
在当前数据上**一次都没被验证过**。三个互相排除的可能：

  A  入口丢弃：非主人的话在进 memory 之前就没了 → 双写代码从没执行
  B  双写有 bug：执行了但 `qq:` 层没写进去
  C  只是没人说话：群聊只占 2.4%，A 一次都没开过口 → 本来就该是空的

`qq:` 层为空**无法区分**这三者。要区分只有一个办法：让 A 在沙盒群里
说一句带 marker 的话，然后看两层是不是都落了。

用法
----
1) 对照组（先确认读取本身没坏，任何状态下都能跑）

    python verify_dual_write.py

2) 查某句话落在哪几层

    python verify_dual_write.py --marker 胃疼

3) 实时观察（推荐）：脚本先记下基线，然后你去沙盒群发一句，脚本轮询

    python verify_dual_write.py --watch 120

判定
----
  group 层有、qq 层有  → 双写正常（情况 C 被排除，入口是通的）
  group 层有、qq 层无  → 双写有 bug（情况 B）
  两层都没有           → 写入没发生（情况 A 或 C，需要再看入口日志）

注意
----
本脚本只读 `fact.json`，不做任何写入，也不会修改配置。
"""

from __future__ import annotations

import argparse
import collections
import datetime
import json
import pathlib
import sys
import time

DEFAULT_FACT = pathlib.Path(
    r"E:\Users\zjx\Desktop\deepseek接QQ小号\data\plugin_data"
    r"\astrbot_plugin_qq_toolbox\memory_v2\fact.json"
)


def load(path: pathlib.Path) -> list[dict]:
    if not path.exists():
        print(f"[!] 文件不存在: {path}")
        return []
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except Exception as e:  # noqa: BLE001
        print(f"[!] 解析失败: {type(e).__name__} {e}")
        return []
    return raw if isinstance(raw, list) else []


def layers(rows: list[dict]) -> tuple[collections.Counter, collections.Counter]:
    own = collections.Counter(str(r.get("owner") or "") for r in rows)
    sub = collections.Counter(str(r.get("subject") or "") for r in rows)
    return own, sub


def brief(own: collections.Counter, sub: collections.Counter, rows: list[dict]) -> None:
    print(f"  总条数: {len(rows)}")
    print("  owner 层:")
    if not own:
        print("    （空）")
    for k, v in own.most_common(8):
        tag = "  <-- 个人层" if k.startswith("qq:") else (
            "  <-- 群层" if k.startswith("group:") else "")
        print(f"    {k!r:28} {v}{tag}")
    print(f"  subject 去重值数: {len(sub)}")
    for k, v in sub.most_common(5):
        print(f"    {k!r:28} {v}")


def stamp(v) -> str:
    try:
        return datetime.datetime.fromtimestamp(int(v or 0)).strftime("%Y-%m-%d %H:%M:%S")
    except Exception:  # noqa: BLE001
        return "?"


def check_marker(rows: list[dict], marker: str) -> int:
    hits = [
        r for r in rows
        if marker in str(r.get("obj") or "")
        or marker in str(r.get("subject") or "")
        or marker in str(r.get("predicate") or "")
    ]
    print(f"\n含 {marker!r} 的记录: {len(hits)} 条")
    for r in hits:
        print(f"  [{stamp(r.get('last_update_ts'))}] owner={r.get('owner')!r} "
              f"subject={r.get('subject')!r} scope={r.get('scope')!r} "
              f"obj={str(r.get('obj'))[:40]!r}")

    g = [r for r in hits if str(r.get("owner") or "").startswith("group:")]
    q = [r for r in hits if str(r.get("owner") or "").startswith("qq:")]

    print(f"\n  群层 group:*  : {len(g)} 条")
    print(f"  个人层 qq:*   : {len(q)} 条")

    if g and q:
        print("  => 双写正常（两层都落了）")
        sc_g = set(str(r.get("scope") or "") for r in g)
        sc_q = set(str(r.get("scope") or "") for r in q)
        if sc_g and sc_q and sc_g != sc_q:
            print(f"  [注意] 两层 scope 不一致：group={sc_g} qq={sc_q}")
        elif sc_g == sc_q:
            print(f"  [记录] 两层 scope 一致：{sc_g}")
        return 0
    if g and not q:
        print("  => 双写有 bug：群层写了、个人层没写")
        return 2
    if q and not g:
        print("  => 只落了个人层，群层没写（群聊那条丢了）")
        return 2
    print("  => 两层都没有：写入没发生（入口丢 or 没人说话），不是双写问题")
    return 3


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--fact", default=str(DEFAULT_FACT))
    ap.add_argument("--marker", default="")
    ap.add_argument("--watch", type=int, default=0)
    ap.add_argument("--sandbox-group", default="",
                    help="沙盒群号。开 watch 时必填，且不能是真实群。")
    ap.add_argument("--speaker", default="",
                    help="测试发言人 QQ 号（A）。开 watch 时必填。")
    ap.add_argument("--force-real", action="store_true",
                    help="允许在真实群上跑。默认拒绝，别用。")
    args = ap.parse_args()

    path = pathlib.Path(args.fact)
    rows = load(path)

    print("=== 对照组：确认读取本身能工作 ===")
    print(f"  文件: {path}")
    print(f"  mtime: {datetime.datetime.fromtimestamp(path.stat().st_mtime) if path.exists() else '?'}")
    own, sub = layers(rows)
    brief(own, sub, rows)

    if own.get("qq:", 0) or any(k.startswith("qq:") for k in own):
        print("\n  [OK] 存在 qq: 层，读取接口正常")
    else:
        print("\n  [!] 当前没有 qq: 层。读取本身没问题（上面能列出 owner 层），")
        print("      但无法据此判断双写是否工作——见下面判定逻辑。")

    if args.marker and args.watch <= 0:
        return check_marker(rows, args.marker)

    if args.watch > 0:
        code = preflight(args, rows)
        if code != 0:
            return code

        base_own = dict(own)
        marker = args.marker or "双写验证标记"
        print(f"\n=== 观察 {args.watch} 秒 ===")
        print(f"  现在去沙盒群 {args.sandbox_group}，用 A（{args.speaker}）发一句：")
        print(f'    "{marker} 我胃疼"')
        print("  （带这个短语，便于精确定位）")
        deadline = time.time() + args.watch
        while time.time() < deadline:
            time.sleep(5)
            now_rows = load(path)
            now_own, _ = layers(now_rows)
            new = {k: v - base_own.get(k, 0) for k, v in now_own.items() if v > base_own.get(k, 0)}
            if new:
                print(f"\n  [变化] {new}")
                base_own = dict(now_own)
                if any(k.startswith("qq:") for k in new):
                    print("  [OK] 出现新的 qq: 层 —— 双写正在工作")
                    rc = check_marker(now_rows, marker)
                    cleanup_report(now_rows, marker)
                    return rc
            else:
                print(f"  ... 等待中（{int(deadline - time.time())}s 剩余）")
        print("\n  超时：没有观察到新写入。可能 A 还没发，或入口拦住了。")
        cleanup_report(load(path), marker)
        return 3

    print("\n=== 判定逻辑 ===")
    print("  group 层有 + qq 层有  → 双写正常")
    print("  group 层有 + qq 层无  → 双写有 bug")
    print("  两层都无               → 写入没发生，需看入口")
    print("\n建议：python verify_dual_write.py --sandbox-group <群号> "
          "--speaker <A的QQ号> --marker <标记> --watch 120")
    return 0


# 真实群，禁止在上面跑测试
_REAL_GROUPS = {"900000001"}


def preflight(args, rows: list[dict]) -> int:
    """开跑前的三条硬检查。不满足直接拒绝，不靠人记。

    第 4 条（召回开关）在这套代码里**没有实现**，见下面的说明。
    """
    print("\n=== 前置检查 ===")
    ok = True

    # ① 群号：必须显式给，且不能是真实群
    if not args.sandbox_group:
        print("  [X] 必须用 --sandbox-group 指定沙盒群号")
        ok = False
    elif args.sandbox_group in _REAL_GROUPS and not args.force_real:
        print(f"  [X] {args.sandbox_group} 是真实群，禁止在上面跑测试数据")
        print("      （确实要跑请加 --force-real，但那会把测试数据写进真实库）")
        ok = False
    else:
        print(f"  [OK] 目标群 {args.sandbox_group} 不是已知真实群")

    # ② 发言人
    if not args.speaker:
        print("  [X] 必须用 --speaker 指定测试发言人 QQ 号")
        ok = False
    else:
        qq_layer = f"qq:{args.speaker}"
        exist = [r for r in rows if str(r.get("owner") or "") == qq_layer]
        if exist:
            print(f"  [!] 基线不干净：{qq_layer} 已有 {len(exist)} 条，"
                  f"无法区分本次写入还是历史遗留")
            print(f"      先确认这些是不是测试残留，再跑")
        else:
            print(f"  [OK] 基线干净：{qq_layer} 当前 0 条")

    # ③ 入口是否丢非主人（本地副本已移除 owner_only_perception，这里只能查数据）
    print("  [OK] 入口：本地 main.py 无 owner_only_perception 开关"
          "（若跑的是远端 4709990，需另外核实）")

    # ④ 召回开关
    print("  [!] 未实现：代码库里没有 recall_disabled / sandbox 配置项，")
    print("      无法自动断言'测试数据不会被召回'。开跑前请人工确认：")
    print("      让 A 说完那句之后，用 B 的账号私聊问一句「A 最近怎么样」，")
    print("      看她会不会说出 marker。说不出 → 隔离有效。")

    # ⑤ 测试数据会污染 R
    print("  [!] 注意：测试写入会同时抬 `qq:<A>` 层的 R 和 has_private_fact，")
    print("      所以**测试期间看到的'亲密度生效了'是假的**——那是测试数据顶上去的。")
    print("      验证只看'两层是不是都落了'，不要顺手去验语气或 confirm。")

    return 0 if ok else 1


def cleanup_report(rows: list[dict], marker: str) -> None:
    """报告 test 数据落点，不删。

    本脚本是只读的——清理需要写库，交给人工或另写脚本。
    这里只把要删的 fact_id 列出来。
    """
    hits = [r for r in rows if marker in str(r.get("obj") or "")]
    if not hits:
        print("\n  [清理] 没有含 marker 的记录，无需清理")
        return
    print(f"\n  [清理] 有 {len(hits)} 条含 marker 的记录留在库里，需要手动删：")
    for r in hits:
        print(f"    fact_id={r.get('fact_id')} owner={r.get('owner')!r}")
    print("  （本脚本只读，不执行删除）")


if __name__ == "__main__":
    sys.exit(main())
