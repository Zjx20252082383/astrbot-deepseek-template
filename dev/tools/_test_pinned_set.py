"""pinned 固定集自检：名字都存在、数量、配置读得到、不计入的冷工具都在网关里。"""

import io
import json
import os
import re

ROOT = r"E:\Users\zjx\Desktop\deepseek接QQ小号"
PLUG = os.path.join(ROOT, "data", "plugins", "astrbot_plugin_shihai_behavior")
TB = os.path.join(PLUG, "modules", "toolbox.py")

# 1) 源码里真实注册的工具名
names = set()
for dp, dn, fs in os.walk(PLUG):
    if "bak" in dp:
        continue
    for f in fs:
        if not f.endswith(".py"):
            continue
        s = io.open(os.path.join(dp, f), encoding="utf-8", errors="ignore").read()
        names |= set(re.findall(r'@filter\.llm_tool\("([a-z_0-9]+)"', s))
        names |= set(re.findall(r'@llm_tool\("([a-z_0-9]+)"', s))
        # 默认名（@llm_tool() 不带参数）：工具名 = 函数名
        names |= set(re.findall(r'@(?:filter\.)?llm_tool\(\)\s*\n\s*(?:async\s+)?def\s+([a-z_0-9]+)',
                                s))
        names |= set(re.findall(r'@(?:filter\.)?llm_tool\(name="([a-z_0-9]+)"', s))
print("插件注册的工具共 %d 个" % len(names))

pinned = set(re.findall(r'"([a-z_0-9]+)"',
                        re.search(r"PINNED_TOOLS = frozenset\(\(([\s\S]*?)\n    \)\)",
                                  io.open(TB, encoding="utf-8").read()).group(1)))
print("固定集 %d 个：%s" % (len(pinned), ",".join(sorted(pinned))))

missing = pinned - names
# 有些工具不是本插件注册的（send_message_to_user / memory_remember 等来自别的插件或框架）：
# 固定集按「名字」过滤的是合并后的工具表，所以只要全局存在即可。这里补一遍全库搜索。
if missing:
    allp = os.path.join(ROOT, "data", "plugins")
    for dp, dn, fs in os.walk(allp):
        if ".bak" in dp:
            continue
        for f in fs:
            if not f.endswith(".py"):
                continue
            s = io.open(os.path.join(dp, f), encoding="utf-8", errors="ignore").read()
            for m in list(missing):
                if ('"%s"' % m) in s or ("def %s(" % m) in s:
                    missing.discard(m)
print("固定集里查不到实现的：", missing or "无")
assert not missing, missing

cold = names - pinned
print("走总机的冷工具 %d 个：%s" % (len(cold), ",".join(sorted(cold))))

# 2) 配置
CFG = os.path.join(ROOT, "data", "config",
                   "astrbot_plugin_shihai_behavior_config.json")
cfg = json.load(io.open(CFG, encoding="utf-8-sig"))
mode = cfg.get("toolbox", {}).get("toolrag_mode")
print("配置 toolrag_mode =", mode)
assert mode == "pinned"

src = io.open(TB, encoding="utf-8").read()
assert '"pinned"' in src and "[pinned] 固定集" in src
assert src.count("PINNED_TOOLS") >= 2

# 3) 粗估固定集 schema 体积（description 取 docstring 首段）
chars = 0
for n in sorted(pinned):
    total = 0
    for dp, dn, fs in os.walk(PLUG):
        if "bak" in dp:
            continue
        for f in fs:
            if not f.endswith(".py"):
                continue
            s = io.open(os.path.join(dp, f), encoding="utf-8", errors="ignore").read()
            m = re.search(r'@filter\.llm_tool\("%s"\)[\s\S]{0,80}?"""([\s\S]*?)"""' % n, s)
            if m:
                total += len(m.group(1))
    chars += total + 120          # 名字/参数结构按 120 字符粗算
print("\n固定集描述合计约 %d 字符 ≈ %d token（不含参数结构细节）"
      % (chars, int(chars / 0.55) if False else int(chars * 0.55)))
