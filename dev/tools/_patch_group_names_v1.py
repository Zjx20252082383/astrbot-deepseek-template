# -*- coding: utf-8 -*-
"""GROUP_NAMES_V1：让她自己看群名、自己记群名。

事实：框架的 aiocqhttp 适配器在
aiocqhttp_platform_adapter.py:218 已经把群名放进事件了——
    abm.group.group_name = event.get("group_name", "N/A")
只是插件从来没读过它，注入里只写群号。所以"她能看群名"这件事一直是现成的，
差的是没人取出来用。

三处改动：
1. 每条群消息进来就把「群号→群名」记下来，落盘 group_names.json（她自己在记）。
2. 所有渲染群名的地方优先用这份真实群名，白名单只做兜底。
3. 新工具 list_my_groups：她可以主动调 get_group_list，一次看清自己在哪些群。
"""
from pathlib import Path
import shutil
import time
import py_compile

MAIN = Path(r"E:\Users\zjx\Desktop\deepseek接QQ小号\data\plugins\astrbot_plugin_shihai_behavior\main.py")
src = MAIN.read_text(encoding="utf-8")
if "GROUP_NAMES_V1" in src:
    print("已打过 GROUP_NAMES_V1")
    raise SystemExit(0)

shutil.copy2(MAIN, MAIN.with_name(MAIN.name + "_bak_gname_" + time.strftime("%Y%m%d_%H%M%S")))

# ---- A. 群名的读取 / 落盘 / 记录
OLD_A = '''    def _group_label(self, gid) -> str:'''
NEW_A = '''    def _group_names_file(self) -> Path:
        return (Path(__file__).resolve().parents[3] / "data" / "plugin_data"
                / "shihai" / "group_names.json")

    def _load_group_names(self) -> dict:
        """群号→群名。她自己记下来的那份，读一次就常驻内存。GROUP_NAMES_V1"""
        cache = getattr(self, "_gname_cache", None)
        if isinstance(cache, dict):
            return cache
        try:
            cache = json.loads(self._group_names_file().read_text(encoding="utf-8"))
            if not isinstance(cache, dict):
                cache = {}
        except Exception:  # noqa: BLE001 - 文件还没建过是正常的
            cache = {}
        self._gname_cache = cache
        return cache

    def _save_group_names(self, cache: dict) -> None:
        try:
            p = self._group_names_file()
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps(cache, ensure_ascii=False, indent=1),
                         encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass

    def _note_group_name(self, event) -> str:
        """群里来消息时，把这条自带的群名记下来。

        QQ 的每条群消息事件里都带 group_name，对应 her 界面上看到的那个名字。
        记下来以后，她在私聊里被问"哪个群是哪个"就答得上来，不用再靠编号猜。
        """
        try:
            gid = ""
            gname = ""
            mo = getattr(event, "message_obj", None)
            g = getattr(mo, "group", None) if mo is not None else None
            if g is not None:
                gid = str(getattr(g, "group_id", "") or "")
                gname = str(getattr(g, "group_name", "") or "").strip()
            if not gid:
                gid = self._origin_group_id(
                    str(getattr(event, "unified_msg_origin", "") or ""))
            if not gid or not gname or gname in ("N/A", "None", "nan"):
                return ""
            cache = self._load_group_names()
            if cache.get(gid) != gname:
                cache[gid] = gname
                self._save_group_names(cache)
                logger.info("[gname] 记下群名 %s = %s", gid, gname)
            return gname
        except Exception as e:  # noqa: BLE001
            logger.warning("[gname] 取群名失败：%s", e)
            return ""

    def _group_label(self, gid) -> str:'''
assert OLD_A in src, "A 锚点没找到"
src = src.replace(OLD_A, NEW_A, 1)

# ---- B. 渲染时优先用真实群名
OLD_B = '''        name = (getattr(self, "GROUP_MSG_WHITELIST", {}) or {}).get(g, "")'''
NEW_B = '''        name = (self._load_group_names().get(g)
                or (getattr(self, "GROUP_MSG_WHITELIST", {}) or {}).get(g, ""))'''
assert OLD_B in src, "B 锚点没找到"
src = src.replace(OLD_B, NEW_B, 1)

# ---- C. 群消息进来先记群名
OLD_C = '''                if "GroupMessage" in _origin:
                    _gb = self._group_recent_block(_origin)'''
NEW_C = '''                if "GroupMessage" in _origin:
                    # GROUP_NAMES_V1：她自己在群里看到的名字，先记一笔
                    self._note_group_name(event)
                    _gb = self._group_recent_block(_origin)'''
assert OLD_C in src, "C 锚点没找到"
src = src.replace(OLD_C, NEW_C, 1)

# ---- D. 新增工具：主动查群列表
OLD_D = '''# PERSON_AND_GROUP_TOOLS 以上两个工具'''
NEW_D = '''    @filter.llm_tool("list_my_groups")
    async def list_my_groups(self, event: AstrMessageEvent, keyword: str = ""):
        """看你自己在哪些群：群名、群号、多少人。想知道"场景2 到底是哪个群"、或者拿不准该往哪个群发话时，先调这个看一眼，照着群名认，不要猜。

        Args:
            keyword (str): 想筛的名字片段，比如"软创赛"；留空就列出你所在的全部群
        """
        bot = getattr(event, "bot", None)
        if bot is None or not hasattr(bot, "call_action"):
            return "这个环境下拿不到群列表（适配器不支持 call_action）。"
        try:
            groups = await bot.call_action("get_group_list")
        except Exception as e:  # noqa: BLE001
            return f"拉群列表失败了：{type(e).__name__}: {e}"
        if not isinstance(groups, list):
            return "群列表返回的格式不对，没读到。"
        kw = str(keyword or "").strip()
        cache = self._load_group_names()
        rows = []
        for g in groups:
            if not isinstance(g, dict):
                continue
            gid = str(g.get("group_id") or "")
            gname = str(g.get("group_name") or "").strip()
            if not gid:
                continue
            if gname:
                cache[gid] = gname
            if kw and kw not in gname:
                continue
            rows.append((gname or "（这个群没读到名字）", gid,
                         g.get("member_count")))
        self._save_group_names(cache)
        if not rows:
            return (f"没找到名字里带「{kw}」的群。" if kw else "群列表是空的。")
        out = [f"你在 {len(rows)} 个群：" if not kw
               else f"名字里带「{kw}」的有 {len(rows)} 个："]
        for gname, gid, n in rows[:20]:
            tail = f"，{n} 人" if isinstance(n, int) else ""
            out.append(f"- {gname}（{gid}{tail}）")
        out.append("（这些名字我已经记下来了，以后说群名我就能对上号。）")
        return "\n".join(out)

# PERSON_AND_GROUP_TOOLS 以上三个工具'''
assert OLD_D in src, "D 锚点没找到"
src = src.replace(OLD_D, NEW_D, 1)

MAIN.write_text(src, encoding="utf-8", newline="\n")
py_compile.compile(str(MAIN), doraise=True)
now = MAIN.read_text(encoding="utf-8")
print("语法通过")
print("标记:", now.count("GROUP_NAMES_V1"), "| list_my_groups:", now.count("list_my_groups"))
