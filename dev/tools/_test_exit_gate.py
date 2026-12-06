"""出口闸自测：文本、历史块、工具返回三条通道走同一套规则。"""

import sys

sys.path.insert(0, r"E:\Users\zjx\Desktop\deepseek接QQ小号\data\plugins\astrbot_plugin_shihai_behavior")

from mcp.types import CallToolResult, TextContent  # noqa: E402

from exit_gate import gate_block, gate_text, gate_tool_result  # noqa: E402

FAIL = []


def check(name, got, want):
    if got != want:
        FAIL.append("%s: 得到 %r，期望 %r" % (name, got, want))


check("时间锚", gate_text("〔11-21 12:29〕我在"), "我在")
check("半角方括号锚", gate_text("[11-21 12:29] 我在"), "我在")
check("括号独白", gate_text("我在（他这是在提醒我…）"), "我在")
check("跨行独白", gate_text("我在\n（想了很多\n很多）\n等你"), "我在\n等你")
check("孤立右括号", gate_text("好\n）\n的"), "好\n的")
check("未闭合左括号行", gate_text("好\n（还没想完"), "好")
check("think 块", gate_text("<think>内部推理</think>答"), "答")
check("元指令回声", gate_text("补充说明：这是系统提示"), "")
check("正常文本不动", gate_text("今天风挺大的"), "今天风挺大的")
check("英文缩写不误伤", gate_text("see (a) and (b)"), "see (a) and (b)")

blk = {"role": "assistant", "content": "〔11-21 12:29〕在的（笑）"}
check("历史块", gate_block(blk)["content"], "在的")

r1 = CallToolResult(content=[TextContent(type="text", text="〔11-21 12:29〕查到 3 条（说明）")])
check("工具返回洗净数", gate_tool_result(r1), 1)
check("工具返回内容", r1.content[0].text, "查到 3 条")

raw = '{"a": [1, 2], "note": "（保留）"}'
r2 = CallToolResult(content=[TextContent(type="text", text=raw)])
check("JSON 不动", gate_tool_result(r2), 0)
check("JSON 原文", r2.content[0].text, raw)

check("空值", gate_text(None), "")
check("None 结果", gate_tool_result(None), 0)

print("通过 %d 项" % 12)
if FAIL:
    print("失败：")
    for f in FAIL:
        print("  -", f)
    raise SystemExit(1)
print("全部通过")
