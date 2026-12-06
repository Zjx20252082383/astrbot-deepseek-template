# -*- coding: utf-8 -*-
"""拆历史块：最近一次会话的消息列表，按 role / 前缀 / 工具结果分类统计字符。

只输出统计与结构标签，不打印对话正文（避免把聊天内容落到终端记录里）。
"""
import json
import re
import sqlite3
from collections import Counter
from pathlib import Path

DB = Path(r"E:\Users\zjx\Desktop\deepseek接QQ小号\data\data_v4.db")
TS_RE = re.compile(r"^\s*[\[（(]?\d{4}[-/]\d{1,2}[-/]\d{1,2}")
NAME_RE = re.compile(r"^(?:\[\d{4}[^\]]*\]\s*)?[^:：]{1,20}[:：]")


def main():
    c = sqlite3.connect(str(DB))
    rows = list(c.execute(
        "select inner_conversation_id, content, updated_at from conversations "
        "order by updated_at desc limit 6"))
    if not rows:
        print("没有会话")
        return
    print("最近会话数: %d" % len(rows))

    for cid, content, upd in rows[:1]:
        try:
            msgs = json.loads(content) if isinstance(content, str) else content
        except Exception as e:
            print("解析失败", e)
            continue
        print("会话 %s 条数 %d" % (str(cid)[:8], len(msgs)))
        roles = Counter()
        chars_by_role = Counter()
        prefix_kind = Counter()
        for m in msgs:
            role = m.get("role") or "?"
            roles[role] += 1
            ct = m.get("content")
            if isinstance(ct, list):
                ct = " ".join(
                    (b.get("text") or b.get("type") or "") if isinstance(b, dict) else str(b)
                    for b in ct)
            ct = str(ct or "")
            chars_by_role[role] += len(ct)
            if TS_RE.match(ct):
                prefix_kind["时间戳前缀"] += 1
            elif NAME_RE.match(ct):
                prefix_kind["昵称前缀"] += 1
            elif ct.startswith("【"):
                prefix_kind["【块】开头"] += 1
            elif "<" in ct[:12] and ">" in ct[:40]:
                prefix_kind["XML/标签"] += 1
            else:
                prefix_kind["纯内容"] += 1

        print("role 分布:", dict(roles))
        print("各 role 字符:", dict(chars_by_role))
        print("开头样式:", dict(prefix_kind))
        total = sum(chars_by_role.values())
        print("消息总字符: %d（平均 %.0f/条）" % (total, total / max(1, len(msgs))))

        # 最后 49 条的构成（diag 里 ctx_msgs≈49）
        tail = msgs[-49:]
        tr = Counter(m.get("role") or "?" for m in tail)
        tc = sum(len(str(m.get("content") or "")) for m in tail)
        print("\n最近 49 条: role %s，字符 %d（平均 %.1f/条）"
              % (dict(tr), tc, tc / max(1, len(tail))))
        # 工具结果条数
        tool_like = sum(1 for m in tail if isinstance(m.get("content"), list)
                        or (m.get("role") == "tool"))
        print("其中 content 为数组/tool 角色的条数: %d" % tool_like)


if __name__ == "__main__":
    main()
