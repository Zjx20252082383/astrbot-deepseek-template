"""SBP_D7b：把成员关系做成"按需查询"，不常驻上下文。

做法：不新增工具（每多一个工具就是每轮 permanent 的 schema 成本），
而是给已有的 list_my_groups 加一个可选参数 scene：
  - 留空 → 老行为，只列群名/群号/人数（约 20 token）
  - 填了 → 只查这一个群的成员与关系，结果只在当轮上下文里出现一次
"""

import json
import pathlib
import py_compile

P = pathlib.Path(r"E:\Users\zjx\Desktop\deepseek接QQ小号\data\plugins\astrbot_plugin_shihai_behavior\main.py")
s = P.read_text(encoding="utf-8")

OLD_DOC = '''    @filter.llm_tool("list_my_groups")
    async def list_my_groups(self, event: AstrMessageEvent, keyword: str = ""):
        """看你自己在哪些群：群名、群号、多少人。想知道"场景2 到底是哪个群"、或者拿不准该往哪个群发话时，先调这个看一眼，照着群名认，不要猜。

        Args:
            keyword (str): 想筛的名字片段，比如"软创赛"；留空就列出你所在的全部群
        """
        bot = getattr(event, "bot", None)'''

NEW_DOC = '''    @filter.llm_tool("list_my_groups")
    async def list_my_groups(self, event: AstrMessageEvent, keyword: str = "",
                             scene: str = ""):
        """看你所在的群：群名、群号、多少人。填 scene 就只看那一个群，并列出成员和关系。
        拿不准该发哪个群、或要判断"这话当着谁的面能说"时先调这个，别猜。

        Args:
            keyword (str): 名字片段，比如"软创赛"；留空列出全部群
            scene (str): 群名或群号；填了就返回这个群的成员与关系
        """
        sc = str(scene or "").strip()
        if sc:
            return self._roster_of(sc)
        bot = getattr(event, "bot", None)'''

OLD_KW = '''            if kw and kw not in gname:
            continue'''
NEW_KW = '''            if kw and kw not in (gname + gid):
                continue'''

ROSTER = '''    def _roster_of(self, scene: str) -> str:
        """SBP_D7b：单个群的成员与关系，只在被问到的那一轮出现在上下文里。

        返回的只有群昵称与关系词，不含真名——真名是私聊里的东西。
        """
        R = self._sbp_registry()
        res = sbp_resolve(scene, R)
        if not res.get("ok"):
            return sbp_render_list(R)
        gid = res["id"]
        S = (R.get("scenes") or {}).get(gid) or {}
        names = S.get("member_names") or {}
        rel = {}
        try:
            p = (Path(__file__).resolve().parents[3] / "data" / "plugin_data"
                 / "shihai" / "known_people_learned.json")
            raw = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
            for qid, v in (raw or {}).items():
                if isinstance(v, dict):
                    lst = [str(x) for x in (v.get("names") or []) if str(x).strip()]
                    if len(lst) >= 2:
                        rel[str(qid)] = lst[1]
                elif isinstance(v, list) and len(v) >= 2:
                    rel[str(qid)] = str(v[1])
        except Exception:  # noqa: BLE001
            pass
        out = ["%s｜%d 人，刚才这个话题里能听见的人："
               % (render_label(R, gid), len(names) or int(S.get("size") or 0))]
        items = sorted([(str(nm), str(qid)) for qid, nm in names.items()])
        for nm, qid in items:
            r = rel.get(qid)
            tail = "＝" + r if r else ""
            out.append("- %s（%s%s）" % (nm, qid, tail))
        if S.get("name_source") != "owner-confirmed":
            out.append("（这个群的名字我还没确认过，先按号码认。）")
        out.append("（这些只在这一次回答里用得上，不用背下来。）")
        return "\\n".join(out)

'''

anchor = "    @filter.llm_tool(\"list_my_groups\")"
for tag, old, new in (("签名+docstring", OLD_DOC, NEW_DOC),):
    n = s.count(old)
    assert n == 1, "%s 命中 %d 次" % (tag, n)
    s = s.replace(old, new, 1)
    print("ok", tag)

n = s.count(anchor)
assert n == 1, "锚点命中 %d 次" % n
s = s.replace(anchor, ROSTER + anchor, 1)
print("ok 插入 _roster_of")

s2 = s.replace("\\n", "\n") if False else s
tmp = P.with_suffix(".py.tmp")
tmp.write_text(s, encoding="utf-8", newline="\n")
py_compile.compile(str(tmp), doraise=True)
tmp.replace(P)
print("已落盘", P.stat().st_size, "字节")
