# -*- coding: utf-8 -*-
"""工具描述冗余度体检：列出向量最相近的工具对。

为什么需要——检索精度的上限由「工具之间能不能区分」决定：
    如果两个工具的描述向量几乎重合，动态检索选中哪个基本靠运气，
    top-k 再怎么调也救不回来；这种情形正确处置是**合并工具**，
    而不是继续调相似度权重。

数据源：data/plugin_data/astrbot_plugin_qq_toolbox/tool_index.json
    {name: {"text": 描述文本, "vec": 1024 维}}
用法：python scripts/token_budget/tool_similarity_pairs.py [阈值，默认 0.85]
"""
import json
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
INDEX = ROOT / "data" / "plugin_data" / "astrbot_plugin_qq_toolbox" / "tool_index.json"


def cosine(a, b):
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


def main():
    thr = float(sys.argv[1]) if len(sys.argv) > 1 else 0.85
    data = json.loads(INDEX.read_text(encoding="utf-8"))
    names = sorted(data.keys())
    print("工具数:", len(names), " 阈值:", thr)
    pairs = []
    for i, n1 in enumerate(names):
        v1 = data[n1]["vec"]
        for n2 in names[i + 1:]:
            s = cosine(v1, data[n2]["vec"])
            if s >= thr:
                pairs.append((s, n1, n2))
    pairs.sort(reverse=True)
    print("超过阈值的工具对:", len(pairs))
    print("\nTop-10（描述层面最难区分的一对就是检索最容易选错的地方）:")
    for s, n1, n2 in pairs[:10]:
        print("  %.3f  %-24s ~ %s" % (s, n1, n2))
    # 按「仪器族前缀」聚合，看是不是同一族内部在互相重合
    print("\n同一前缀族内部的高相似对（前 12）:")
    fam = {}
    for s, n1, n2 in pairs:
        pre = n1.split("_")[0]
        if n1.split("_")[0] == n2.split("_")[0] or n1[:4] == n2[:4]:
            fam.setdefault(pre, []).append((s, n1, n2))
    for pre, items in sorted(fam.items(), key=lambda kv: -len(kv[1]))[:6]:
        print("  [%s] %d 对，最高 %.3f" % (pre, len(items), items[0][0]))
        for s, n1, n2 in items[:3]:
            print("       %.3f %s ~ %s" % (s, n1, n2))


if __name__ == "__main__":
    main()
