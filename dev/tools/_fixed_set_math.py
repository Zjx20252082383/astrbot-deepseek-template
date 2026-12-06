# -*- coding: utf-8 -*-
"""算三笔账：现在动态集 / 固定 26 个 / 固定 21 个，各自每轮多少 token、全价多少。

核心假设（有实测支撑）：
  · 集合不变 → 前缀命中率接近 11-11 的 89.6%（那天用静态 CORE_TOOLS，固定集）
  · 集合每轮变 → 命中率 21.3%（11-19 实测）
  · 未命中 2 元/百万、命中 0.1 元/百万、输出 8 元/百万
  · 中文 1 token ≈ 1.82 字符（0.55 token/字）
"""
import json

ROOT = r"E:\Users\zjx\Desktop\deepseek接QQ小号"
RT = ROOT + r"\data\plugin_data\astrbot_plugin_qq_toolbox\runtime_tools.json"

data = json.load(open(RT, encoding="utf-8"))
items = data if isinstance(data, list) else data.get("tools", [])
chars = {}
for t in items:
    n = t.get("name") or t.get("function", {}).get("name", "?")
    chars[n] = len(json.dumps(t, ensure_ascii=False))
chars["post_douyin"] = 1067  # 已压缩后的真实值

# 7 天内 ≥2 次真实调用的工具（含 1 次但功能不可替代的）
ACTIVE = ["post_douyin", "reply_douyin_comment", "read_douyin_comments", "submit_douyin_code",
          "check_likes", "cover_song_by_name", "cover_audio", "send_voice", "send_sticker",
          "add_sticker", "write_diary", "read_diary", "shihai_recall", "recall_transcript",
          "remember_commitment", "send_message_to_user", "query_schedule", "dafeiyu_draw",
          "dafeiyu_sing", "create_future_task", "web_search_bocha"]
# 鑫鑫点名要保留的功能
KEEP_BY_USER = ["qq_post_feed", "qq_ai_post_feed", "qq_set_signature", "get_user_info",
                "tune_cover_params"]

def total(names):
    miss = [n for n in names if n not in chars]
    return sum(chars.get(n, 0) for n in names), miss

a_sum, a_miss = total(ACTIVE)
b_sum, b_miss = total(ACTIVE + KEEP_BY_USER)

print("现在（动态 19 个，集合每轮变）：7,891 字符，命中 21.3%")
print()
print("方案 A：固定 %d 个（真在用 %d + 你要求保留 %d）"
      % (len(ACTIVE) + len(KEEP_BY_USER), len(ACTIVE), len(KEEP_BY_USER)))
print("  schema 合计 %d 字符%s" % (b_sum, ("（清单里没有：%s）" % "、".join(b_miss)) if b_miss else ""))
print("方案 B：固定 %d 个（只留真在用）" % len(ACTIVE))
print("  schema 合计 %d 字符%s" % (a_sum, ("（清单里没有：%s）" % "、".join(a_miss)) if a_miss else ""))
print()

ROUNDS = 233
for name, c in (("现在", 7891), ("方案 A", b_sum), ("方案 B", a_sum)):
    tok = c * 0.55
    hit = 0.213 if name == "现在" else 0.896
    full = tok * (1 - hit)
    print("%s：%d 字符 ≈ %.0f token，命中 %.1f%% → 全价 %.0f token"
          % (name, c, tok, hit * 100, full))
    print("   每轮工具块成本 %.5f 元（命中部分按 0.1、未命中按 2）"
          % ((tok * hit * 0.1 + full * 2) / 1e6))
    print("   日化（%d 轮）%.2f 元" % (ROUNDS, (tok * hit * 0.1 + full * 2) / 1e6 * ROUNDS))
    print()

print("注：这是**完整 schema** 口径。配置里 tool_schema_mode=skills_like，")
print("    实际首轮下发的是 light schema（不含参数定义，字符更少），")
print("    所以真实金额比上表更低——但**比例关系不变**：集合变 → 全价。")
