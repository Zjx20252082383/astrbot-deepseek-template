# -*- coding: utf-8 -*-
"""续轮短路单测：同一句 query 的第二次请求必须不再调用 embedding。

背景：tool loop 每追加一次工具结果就再请求一次模型，query 取自
event.message_str，续轮与首轮是**同一句**。改造前每次都跑 embed + 全量打分，
产出的 keep 与上一轮逐字相同。这里验证短路生效且集合不变。
"""
import asyncio, sys, os
sys.path.insert(0, r"E:\Users\zjx\Desktop\deepseek接QQ小号\plugins")

from astrbot_plugin_shihai_behavior.modules import tool_retriever as tr


class FakeRetriever(tr.ToolRetriever):
    def __init__(self):
        super().__init__(cache_path="<mem>", api_base="http://x", api_key="k", top_k=3)
        self._loaded = True
        self._sticky_loaded = True
        self.embed_calls = 0

    async def _embed(self, texts):
        self.embed_calls += 1
        return [[1.0, 0.0, 0.0] for _ in texts]

    def _save_sticky(self):
        pass


def fake_index():
    return {
        "post_douyin": {"text": "发抖音", "vec": [1.0, 0.0, 0.0]},
        "send_message_to_user": {"text": "发消息", "vec": [0.9, 0.1, 0.0]},
        "write_diary": {"text": "写日记", "vec": [0.0, 1.0, 0.0]},
        "query_schedule": {"text": "查课表", "vec": [0.0, 0.0, 1.0]},
    }


async def main():
    r = FakeRetriever()
    r._index = fake_index()
    q = "今天下午帮我把那条抖音发出去，文案你定"

    # 第 1 次：正常检索（会 embed 一次）
    k1, s1 = await r.select(q, sid="sid-A")
    assert r.embed_calls == 1, r.embed_calls
    print("首轮 embed 次数 =", r.embed_calls, "| keep =", k1)

    # 第 2 次：同一句（续轮）→ 必须短路，embed 次数不增，keep 逐字相同
    k2, s2 = await r.select(q, sid="sid-A")
    assert r.embed_calls == 1, "续轮不该再 embed，实际 %d" % r.embed_calls
    assert k2 == k1, (k1, k2)
    assert s2 == [] and s1 != [], (s1, s2)
    print("续轮 embed 次数 =", r.embed_calls, "| keep 相同 = True")

    # 第 3 次：换了句话 → 必须真的重新检索
    k3, s3 = await r.select("给我讲个笑话吧", sid="sid-A")
    assert r.embed_calls == 2, "换 query 必须重新检索，实际 %d" % r.embed_calls
    print("换话题 embed 次数 =", r.embed_calls)

    # 另一个会话不受影响
    k4, _ = await r.select(q, sid="sid-B")
    assert r.embed_calls == 3
    print("新会话 embed 次数 =", r.embed_calls)

    print("\n全部通过")


asyncio.run(main())
