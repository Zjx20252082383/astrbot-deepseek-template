# -*- coding: utf-8 -*-
"""读 toolbox.py 里真实的 TOOL_DENY，回放 486 轮日志，算下架后每轮省多少钱。

和旧版 _deny_preview.py 的区别：名单不再硬编码，直接 ast 读源码，
避免"改完代码忘了同步脚本"这种自己骗自己。
"""
import ast, json, re

ROOT = r"E:\Users\zjx\Desktop\deepseek接QQ小号"
TB = ROOT + r"\plugins\astrbot_plugin_shihai_behavior\modules\toolbox.py"
RT = ROOT + r"\data\plugin_data\astrbot_plugin_qq_toolbox\runtime_tools.json"
LOG = ROOT + r"\data\logs\astrbot.log"

src = open(TB, encoding="utf-8-sig").read()
tree = ast.parse(src)
deny = set()
for node in ast.walk(tree):
    tgt = None
    if isinstance(node, ast.Assign) and len(node.targets) == 1:
        tgt = getattr(node.targets[0], "id", "")
    elif isinstance(node, ast.AnnAssign):
        tgt = getattr(node.target, "id", "")
    if tgt == "TOOL_DENY":
        # frozenset((a, b, c)) 的参数是一个 ast.Tuple，要展开一层
        val = node.value
        seq = None
        if isinstance(val, ast.Call) and val.args:
            seq = val.args[0]
        elif isinstance(val, (ast.Tuple, ast.Set)):
            seq = val
        if isinstance(seq, (ast.Tuple, ast.Set, ast.List)):
            for el in seq.elts:
                if isinstance(el, ast.Constant) and isinstance(el.value, str):
                    deny.add(el.value)
print("源码里的 TOOL_DENY：%d 个" % len(deny))
print("  " + "、".join(sorted(deny)))

data = json.load(open(RT, encoding="utf-8"))
items = data if isinstance(data, list) else data.get("tools", [])
chars = {}
for t in items:
    n = t.get("name") or t.get("function", {}).get("name", "?")
    chars[n] = len(json.dumps(t, ensure_ascii=False))
# post_douyin 已压缩到 1,067（runtime_tools.json 是旧快照，仍是 1,775）
if "post_douyin" in chars:
    chars["post_douyin"] = 1067

KEEP = re.compile(r"保留=([^\s]+)")
rows, before, after = 0, 0, 0
hit = {n: 0 for n in deny}
for line in open(LOG, encoding="utf-8", errors="replace"):
    m = KEEP.search(line)
    if not m:
        continue
    names = [x for x in m.group(1).split(",") if x]
    rows += 1
    b = sum(chars.get(n, 0) for n in names)
    a = sum(chars.get(n, 0) for n in names if n not in deny)
    before += b
    after += a
    for n in names:
        if n in deny:
            hit[n] = hit.get(n, 0) + 1

print("\n回放 %d 轮" % rows)
print("每轮 schema 均值：%d → %d（省 %d，%.1f%%）"
      % (before / rows, after / rows, (before - after) / rows,
         100.0 * (before - after) / before))
saved_tok = (before - after) / rows / 0.55
print("折 token（0.55 字/token）：%.0f / 轮" % saved_tok)
print("\n各工具在回放里出现的轮次：")
for n in sorted(deny, key=lambda x: -hit.get(x, 0)):
    print("  %-32s %4d 轮  %5d 字符" % (n, hit.get(n, 0), chars.get(n, 0)))
print("\n注意：这 %d 个里只有被检索选进 keep 的才真正省下空间；"
      "没进 keep 的，删了省的是检索池与偶发占位。" % len(deny))
