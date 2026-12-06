# -*- coding: utf-8 -*-
"""验证 tool_retriever 的「常驻钉入」修复（踩坑案例 #20261120-01/02）。

不联网、不读真实 sticky：直接调 _pin_resident 与 select 的纯逻辑部分。
"""
import asyncio
import sys

sys.path.insert(0, r"E:\Users\zjx\Desktop\deepseek接QQ小号\plugins")

from astrbot_plugin_shihai_behavior.modules import tool_retriever as tr

FAIL = []


def chk(name, cond, extra=""):
    print(("  OK  " if cond else "  FAIL") + f"  {name} {extra}")
    if not cond:
        FAIL.append(name)


def make():
    r = tr.ToolRetriever.__new__(tr.ToolRetriever)
    r._sticky = {}
    r._sticky_age = {}
    r._last_query = {}
    r._sticky_loaded = True
    r._loaded = True
    r._index = {}
    r.top_k = 10
    r.alpha = 0.7
    return r


# ---- 1 顺序表本身 ----
order = list(tr.RESIDENT_ORDER)
chk("常驻条目=28", len(order) == 28, f"实际 {len(order)}")
chk("常驻无重复", len(set(order)) == len(order))
chk("仍可按集合判成员", "qq_post_feed" in tr.RESIDENT_TOOLS)

# ---- 2 旧粘滞集（重启前那 20 个）钉入 ----
OLD = ["get_weather_meme", "query_schedule", "recall_transcript", "memory_remember",
       "send_message_to_user", "post_douyin", "shihai_recall", "uapi_misc_weather",
       "shihai_tune", "deepseek_money", "shihai_dream_now", "revise_class_block",
       "task_set_context", "travel_plan", "psyche_tune", "qq_list_feeds",
       "commitment_update", "remember_commitment", "create_future_task",
       "delete_future_task"]
r = make()
out = r._pin_resident(OLD, "sidtest")
chk("钉入后不超 STICKY_MAX", len(out) <= tr.STICKY_MAX, f"={len(out)}")
chk("前 28 个 = 固定顺序", out[:28] == order)
chk("qq_post_feed 已补齐", "qq_post_feed" in out)
chk("write_diary 已补齐", "write_diary" in out)
chk("web_search_bocha 已补齐", "web_search_bocha" in out)
chk("tune_cover_params 已补齐", "tune_cover_params" in out)
chk("二次钉入幂等", r._pin_resident(out, "sidtest") == out)

# ---- 3 全新会话（无 prev）也要带满常驻 ----
r2 = make()
keep_new = list(tr.RESIDENT_ORDER) + ["travel_plan", "psyche_tune"]
chk("新会话前 28 即常驻", r2._pin_resident(keep_new)[:28] == order)

# ---- 4 select 主路径（mock embedding，验证 keep 含全部常驻且顺序固定）----
class FakeResp:
    status = 200

    async def json(self):
        return {"data": [{"index": 0, "embedding": [1.0, 0.0]}]}

    async def text(self):
        return ""

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False


class FakeSession:
    def post(self, *a, **k):
        return FakeResp()

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False


async def fake_embed(texts):
    return [[1.0, 0.0] for _ in texts]


r3 = make()
r3._index = {"send_voice": {"text": "发送语音", "vec": [1.0, 0.0]},
             "check_likes": {"text": "看看点赞", "vec": [0.9, 0.1]},
             "travel_plan": {"text": "出行计划", "vec": [0.5, 0.5]}}
r3._embed = fake_embed
keep, scored = asyncio.run(r3.select("在吗", sid="s3"))
chk("select 后仍含全部常驻", all(n in keep for n in tr.RESIDENT_ORDER), f"{len(keep)} 个")
chk("select 后顺序固定", keep[:28] == order, f"前28={keep[:4]}...")

print()
print("失败项:", FAIL if FAIL else "无，全部通过")
sys.exit(1 if FAIL else 0)
