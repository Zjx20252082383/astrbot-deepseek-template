# -*- coding: utf-8 -*-
"""同族工具一起召回：同族 description 太像、向量互相挤压，命中一个就给整族。

族都很小，代价低于漏召；FAMILIES 是唯一分组表。纯数据 + 纯函数，不依赖 astrbot。
"""

from __future__ import annotations

FAMILIES: tuple[tuple[str, ...], ...] = (
    # 定时/未来任务族：用户说"提醒我"时到底是想建、想看、想改还是想删，模型看全了才选得对
    ("create_future_task", "delete_future_task", "list_future_tasks",
     "task_list", "task_confirm", "task_done", "task_ignore",
     "task_set_context", "query_schedule", "remember_commitment"),
    # 检索族：其余搜索工具因 key 为空命中即 401，已下架，别加回；当前只剩 bocha
    ("web_search_bocha",),
    # 说说族：发、看、赞、评、删 是一条链上的动作
    ("qq_post_feed", "qq_ai_post_feed", "qq_list_feeds", "qq_like_feed",
     "qq_comment_feed", "qq_reply_comment", "qq_delete_feed", "qq_like_card"),
    # 抖音族
    ("post_douyin", "submit_douyin_code", "check_likes",
     "reply_douyin_comment", "read_douyin_comments"),
    # 识海调参族
    ("shihai_tune", "psyche_tune", "behavior_tune", "tune_cover_params"),
)


def expand(picked: list[str], hi: int = 8) -> list[str]:
    """命中族内成员且落在前 hi 名高置信前缀，就把整族并入（保序去重）。

    hi=8 是评测拐点，再大只增 token、不增召回。
    """
    out = list(picked)
    hit = set(picked[:max(1, int(hi))])
    for fam in FAMILIES:
        if hit & set(fam):
            out.extend(n for n in fam if n not in out)
    return out
