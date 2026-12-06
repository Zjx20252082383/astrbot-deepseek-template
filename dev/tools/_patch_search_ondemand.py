"""把两个框架 web_search 移出常驻（2026-11-21 鑫鑫定）。

口径：不是删能力，是「这一句真的要查才下发」。
- 从 CORE_TOOLS 摘掉 → off 模式（纯静态）不再带它们；
- active 模式加检索意图闸：query 没有检索词就不下发，粘滞集里留着也剔掉。
"""

import io
import py_compile
import re
import shutil
import time

TB = (r"E:\Users\zjx\Desktop\deepseek接QQ小号\data\plugins"
      r"\astrbot_plugin_shihai_behavior\modules\toolbox.py")
TS = time.strftime("%Y%m%d_%H%M")

OLD1 = ('        "read_diary", "send_sticker", "shihai_inject_emotion", "qq_set_signature",\n'
        '        "web_search_bocha", "dafeiyu_draw", "create_future_task", "qq_list_feeds",')

NEW1 = ('        "read_diary", "send_sticker", "shihai_inject_emotion", "qq_set_signature",\n'
        '        "dafeiyu_draw", "create_future_task", "qq_list_feeds",')

OLD2 = "        \"commitment_list\", \"commitment_update\", \"commitment_delete\",\n    ))\n"

NEW2 = '''        "commitment_list", "commitment_update", "commitment_delete",
    ))

    # 按需工具（2026-11-21 鑫鑫定）：查资料只在「这一句真的要查」时下发。
    # 两个 web_search 的 schema 合计 3,304 字符 ≈ 1,818 token；常驻等于每轮都为
    # 一个多半用不上的能力付钱，而且它一旦随检索结果进进出出，工具块跟着抖，
    # 前缀缓存就从工具块那一段开始重算。
    SEARCH_ON_DEMAND = frozenset(("web_search_bocha", "web_search_tavily"))
    # 检索意图词：宁窄不宽。"为什么/是什么"不算——那是聊天，不是查资料。
    _SEARCH_INTENT = re.compile(
        r"(搜索|搜一下|搜搜|搜索一下|查一下|查查|查资料|帮我查|联网|"
        r"新闻|热点|最新|几号|多少钱|汇率|股价|天气|上映|赛程|官网|"
        r"search|google|bing|百度)"
    )
'''

OLD3 = ('''            retriever = None
            keep_dynamic: list[str] = []
            scored: list[tuple[str, float]] = []
            if mode in ("shadow", "active"):''')

NEW3 = ('''            retriever = None
            keep_dynamic: list[str] = []
            scored: list[tuple[str, float]] = []
            query = ""
            if mode in ("shadow", "active"):''')

OLD4 = ('''            if mode == "active" and retriever is not None and keep_dynamic:
                keep_set = set(keep_dynamic)''')

NEW4 = ('''            # 按需闸：这一句没有检索意图，就把两个 web_search 从本轮集合里剔掉。
            # 粘滞选择（只增不减）会把上周选过的工具一直带着，所以闸必须每轮跑。
            if keep_dynamic and not self._search_intent(query):
                _sq = [n for n in keep_dynamic if n in self.SEARCH_ON_DEMAND]
                if _sq:
                    keep_dynamic = [n for n in keep_dynamic
                                    if n not in self.SEARCH_ON_DEMAND]
                    logger.info("[toolrag] 本轮无检索意图，web_search 不下发：%s",
                                ",".join(_sq))
            if mode == "active" and retriever is not None and keep_dynamic:
                keep_set = set(keep_dynamic)''')

METHOD = '''    def _search_intent(self, query: str) -> bool:
        """这一句是不是在要求查资料。空 query 一律算否。"""
        try:
            return bool(self._SEARCH_INTENT.search(str(query or "")))
        except Exception:  # noqa: BLE001
            return False

'''


def main():
    src = io.open(TB, encoding="utf-8").read()
    if not re.search(r"(?m)^import re$", src):
        src = src.replace("from __future__ import annotations\n",
                          "from __future__ import annotations\n\nimport re\n", 1)
    for old in (OLD1, OLD2, OLD3, OLD4):
        n = src.count(old)
        assert n == 1, "命中 %d 次：%r" % (n, old[:40])
    src = src.replace(OLD1, NEW1).replace(OLD2, NEW2)
    src = src.replace(OLD3, NEW3).replace(OLD4, NEW4)
    anchor = "    def _toolrag_mode(self) -> str:"
    assert src.count(anchor) == 1
    src = src.replace(anchor, METHOD + anchor, 1)
    shutil.copy2(TB, TB[:-3] + ".bak_search_ondemand_%s" % TS)
    io.open(TB, "w", encoding="utf-8", newline="\n").write(src)
    py_compile.compile(TB, doraise=True)
    print("OK toolbox.py：web_search 已移出常驻（4 处改动，编译通过）")


main()
