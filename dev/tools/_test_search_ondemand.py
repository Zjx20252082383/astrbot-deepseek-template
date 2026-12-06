"""校验 web_search 按需闸：源码里不再常驻 + 意图词判定正确。"""

import io
import re

TB = (r"E:\Users\zjx\Desktop\deepseek接QQ小号\data\plugins"
      r"\astrbot_plugin_shihai_behavior\modules\toolbox.py")
src = io.open(TB, encoding="utf-8").read()

core = re.search(r"CORE_TOOLS = frozenset\(\(([\s\S]*?)\n    \)\)", src).group(1)
names = set(re.findall(r'"([a-z_0-9]+)"', core))
assert "web_search_bocha" not in names, "web_search_bocha 仍在常驻"
assert "web_search_tavily" not in names, "web_search_tavily 仍在常驻"
print("CORE_TOOLS 共 %d 个，两个 web_search 已移出" % len(names))

assert "SEARCH_ON_DEMAND" in src and "_search_intent" in src
assert src.count("本轮无检索意图") == 1

pat_src = re.search(r"_SEARCH_INTENT = re\.compile\(\n(.*?)\n    \)", src, re.S).group(1)
pat = re.compile("".join(re.findall(r'"([^"]*)"', pat_src)))

CASES = [
    ("帮我搜一下大连明天天气", True),
    ("查查软创赛的赛程", True),
    ("这个梗是什么意思", False),
    ("你为什么突然不说话", False),
    ("今天好累啊", False),
    ("官网报名截止几号", True),
    ("", False),
]
bad = []
for q, want in CASES:
    got = bool(pat.search(q))
    if got != want:
        bad.append((q, want, got))
    print("%-24s 期望 %-5s 实际 %s" % (q or "(空)", want, got))

if bad:
    raise SystemExit("判定错误：%r" % (bad,))
print("\n意图闸 %d/%d 正确" % (len(CASES), len(CASES)))
