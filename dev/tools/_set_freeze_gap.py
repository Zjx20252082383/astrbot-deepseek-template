# -*- coding: utf-8 -*-
"""把记忆冻结/提炼间隔 30 → 60 分钟，动手前先备份。

为什么要改：memory_watch 里 freeze_gap_minutes 是"两次固结之间的最小间隔"，
每次固结都会**单独付一次 LLM 调用**（_mem_commit → text_chat，prompt 是那段
1,200 字的对话原文，system 是 _COMMIT_PROMPT），这一路完全不进前缀缓存，
是本轮账单里"无可见调用"那 0.83 元的主力之一。30 → 60 分钟约把次数减半，
代价只是事件摘要晚半小时落库（pending 不丢，事件照旧排队）。
"""
import json, os, shutil, time

P = r"E:\Users\zjx\Desktop\deepseek接QQ小号\data\config\astrbot_plugin_shihai_behavior_config.json"

raw = open(P, "rb").read()
bom = raw.startswith(b"\xef\xbb\xbf")
data = json.loads(raw.decode("utf-8-sig"))
old = data.get("freeze_gap_minutes")
print("原值 freeze_gap_minutes =", old)
if old == 60:
    print("已经是 60，无需改动")
    raise SystemExit(0)

bak = P + ".bak_" + time.strftime("%Y%m%d_%H%M%S")
shutil.copy2(P, bak)
print("备份 ->", os.path.basename(bak))

data["freeze_gap_minutes"] = 60
txt = json.dumps(data, ensure_ascii=False, indent=2)
if bom:
    open(P, "wb").write(b"\xef\xbb\xbf" + txt.encode("utf-8"))
else:
    open(P, "w", encoding="utf-8").write(txt)
print("新值 freeze_gap_minutes =", json.loads(open(P, encoding="utf-8-sig").read())["freeze_gap_minutes"])
