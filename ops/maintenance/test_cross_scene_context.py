# -*- coding: utf-8 -*-
"""验证私聊里补群背景这条链路：从真实 session_state.json 解析出群号，
再用真实 transcript 库补出群原话。

不启动 AstrBot：抽出 _origin_group_id / _owner_group_ids / _group_recent_block
三段源码，用一个假 self 绑定已经加载好的 SessionStore 与 TranscriptStore。
"""
import ast
import json
import sys
import textwrap
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "data/plugins/astrbot_plugin_shihai_behavior"))
sys.path.insert(0, str(ROOT / "ops" / "maintenance"))

from _tmp_dbcopy import copy_db                     # noqa: E402
from modules.transcript_store import TranscriptStore  # noqa: E402

MAIN = ROOT / "data/plugins/astrbot_plugin_shihai_behavior/main.py"
SESS = ROOT / "data/plugin_data/astrbot_plugin_qq_toolbox/memory_v2/session_state.json"
DB = ROOT / "data/plugin_data/astrbot_plugin_qq_toolbox/memory_v2/transcript.db"
TMP = ROOT / "scripts/_tmp_ctx_copy.db"

FAIL = []


def check(name, cond, detail=""):
    print(("OK   " if cond else "FAIL ") + name + (("  " + detail) if detail else ""))
    if not cond:
        FAIL.append(name)


METHODS = ("_origin_group_id", "_owner_group_ids", "_group_recent_block",
           "_pick_ctx_rows", "_render_ctx_rows", "_ctx_worthy", "_ctx_hot")


def load_parts():
    """从 main.py 抽方法与类常量，避免测试另写一份逻辑（那测的就不是真代码）。"""
    src = MAIN.read_text(encoding="utf-8")
    tree = ast.parse(src)
    code, consts = {}, {}
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef) and node.name == "ShihaiBehaviorPlugin":
            for item in node.body:
                if isinstance(item, ast.FunctionDef) and item.name in METHODS:
                    code[item.name] = textwrap.dedent(
                        ast.get_source_segment(src, item))
                elif isinstance(item, ast.Assign):
                    for t in item.targets:
                        if isinstance(t, ast.Name) and t.id.startswith("_CTX_"):
                            consts[t.id] = ast.literal_eval(item.value)
    return code, consts


class Cfg:
    def get(self, k, v=None):
        return v


class FakeSess:
    """SessionStore 的最小替身：真实实现是 modules/selfstate.py L61 的 items 字典。"""

    def __init__(self, items):
        self.items = items


class Fake:
    pass


def main():
    code, consts = load_parts()
    missing = [k for k in METHODS if k not in code]
    check("五段方法都在源码里", not missing, str(missing))
    if missing:
        return 1
    check("去噪与信号词常量都在", len(consts) >= 3, str(sorted(consts)))

    copy_db(DB, TMP)

    ns = {"time": __import__("time"), "logger": __import__("logging").getLogger("t")}
    body = "\n".join(code[k] for k in METHODS)
    exec(body, ns)
    F = Fake()
    F.config = Cfg()
    F._sess = FakeSess(
        json.loads(SESS.read_text(encoding="utf-8")).get("items", {}))
    F._transcript = TranscriptStore(TMP)
    for k, v in consts.items():
        setattr(F, k, v)
    F._origin_group_id = __import__("types").MethodType(
        ns["_origin_group_id"], F)
    for k in ("_ctx_worthy", "_ctx_hot", "_pick_ctx_rows"):
        setattr(F, k, __import__("types").MethodType(ns[k], F))
    # staticmethod 不能绑 self：挂成实例属性后，F._render_ctx_rows(rows) 只传 rows
    setattr(F, "_render_ctx_rows", ns["_render_ctx_rows"])
    F.owner_qid = ""

    # ---- 群号解析 ----
    keys = list(F._sess.items.keys())
    check("会话分片里确有群会话键",
          any("GroupMessage" in k for k in keys), str(len(keys)) + " 个分片")

    # owner_qid 取分片里出现的发言人号（测试环境不写死真号）
    gids_sid = [k for k in keys if "GroupMessage" in k]
    if gids_sid:
        tail = gids_sid[0].split(":")[2]
        F.owner_qid = tail.rsplit("_", 1)[0]
        expect_gid = tail.rsplit("_", 1)[1]
        got = ns["_owner_group_ids"](F)
        check("_owner_group_ids 能解析出群号",
              expect_gid in got and len(got) >= 1,
              f"{got}（应含 {expect_gid}，多群合法）")
        check("_origin_group_id 与分片一致",
              ns["_origin_group_id"](F, gids_sid[0]) == expect_gid)

        # ---- 私聊里补群背景 ----
        # 窗口按库内真实时间给足：库里最后一条群消息可能已是一小时前，
        # 用默认 30 分钟窗会因"确实没有新话"而返回空，测不出逻辑对错。
        blk = ns["_group_recent_block"](
            F, "qq:FriendMessage:x", minutes=720, limit=20, gids=got,
            in_private=True)
        check("私聊模式能补出群背景", bool(blk), f"{len(blk)} 字符")
        check("私聊块标题明确是群里的",
              "群里的原话" in blk if blk else False)
        # 多群时必须分段并标出群号，否则她会把 A 群的事答成 B 群的
        if len(got) > 1:
            check("多群时按群分开列并标了群号",
                  ("按群分开列" in blk) and all(g in blk for g in got),
                  f"群号 {got}")
        check("私聊块每行带时间与发言人",
              blk.count("：") >= 2 if blk else False)
        check("私聊块提示别混淆两处语境",
              "别混成咱俩私聊" in blk if blk else False)
        check("不传 gids 时群会话也能补",
              bool(ns["_group_recent_block"](F, gids_sid[0], minutes=720,
                                             in_private=False)))
    else:
        check("找不到群会话分片，跳过后续", False, "session_state 里无群键")

    # ---- 非主人不应拿到群号 ----
    F.owner_qid = "1000000000"
    check("非主人取不到群号", ns["_owner_group_ids"](F) == [], "应为空")

    # ---- 去噪：表情包和"？"不能占掉上下文窗口 ----
    check("表情包被剔除",
          F._ctx_worthy({"role": "user", "content": "[QQ黄脸表情：编号317]"}) is False)
    check("单问号被剔除",
          F._ctx_worthy({"role": "user", "content": "？"}) is False)
    check("「嗯」被剔除",
          F._ctx_worthy({"role": "user", "content": "嗯"}) is False)
    check("空内容被剔除",
          F._ctx_worthy({"role": "user", "content": "   "}) is False)
    check("正常一句话保留",
          F._ctx_worthy({"role": "user", "content": "明天高数竞赛"}) is True)
    check("她自己说的话永远保留（哪怕是单个问号）",
          F._ctx_worthy({"role": "assistant", "content": "？"}) is True)

    # ---- 大群加权：有人有事才优先 ----
    check("事件类消息算信号",
          F._ctx_hot({"role": "user", "content": "明天高数竞赛"}) is True)
    check("纯闲聊不算信号",
          F._ctx_hot({"role": "user", "content": "今天天气不错"}) is False)
    check("@ 也算信号",
          F._ctx_hot({"role": "user", "content": "@小满 在吗"}) is True)

    print()
    if FAIL:
        print(f"失败 {len(FAIL)} 项: {FAIL}")
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
