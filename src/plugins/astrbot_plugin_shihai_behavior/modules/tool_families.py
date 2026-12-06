# -*- coding: utf-8 -*-
"""工具族（同族共同召回）。纯数据 + 纯函数，不依赖 astrbot，便于评测脚本复用。

动机（40 条真实判定集实测，scripts/token_budget/query_set_result.csv）：
  三条 MISS 全部是同族互斥挤压——"提醒我明天七点起床" 把 create_future_task
  挤到第 48 名，"你现在都记着哪些提醒" 把 list_future_tasks 挤到第 60 名。
  同族工具 description 高度相似，语义向量天然混在一起，单靠 top-k 无法稳定选中
  对的那一个。解法不是调阈值、更不是把全量工具塞回模型，而是：一旦命中某族任一
  成员，就把整族一起给模型。族都很小（任务族 856 字符 / 搜索族 664 字符），
  代价远低于一次漏召。
"""

from __future__ import annotations

FAMILIES: tuple[tuple[str, ...], ...] = (
    # 定时/未来任务族：用户说"提醒我"时到底是想建、想看、想改还是想删，模型看全了才选得对
    ("create_future_task", "delete_future_task", "list_future_tasks",
     "task_list", "task_confirm", "task_done", "task_ignore",
     "task_set_context", "query_schedule", "remember_commitment"),
    # 联网检索族：web_search / bocha / 抓取 互为兜底
    # （web_search_tavily / tavily_extract_web_page / uapi_misc_hotboard 已下架：
    #   前两者 key 为空、后者 uapi key 为空，命中即 401，留着只占 schema）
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
    """命中族内成员且落在高置信前缀（前 hi 名）→ 整族并入（保持原顺序，去重）。

    hi=8 是量出来的最省点（40 条判定集，K=10）：
      hi=1..5 → 召回 39/40，约 1.6k~2.1k 字符；
      hi=8    → 召回 40/40，约 2.5k 字符；
      hi=10   → 召回 40/40，约 2.7k 字符（多花的 0.2k 是白花的）。
    全量 71 工具约 30.2k 字符，即 hi=8 仍保留约 92% 的压缩率。
    """
    out = list(picked)
    hit = set(picked[:max(1, int(hi))])
    for fam in FAMILIES:
        if hit & set(fam):
            out.extend(n for n in fam if n not in out)
    return out
