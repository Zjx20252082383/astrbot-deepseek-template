# -*- coding: utf-8 -*-
"""外部素材的落地规则（纯函数，不依赖 astrbot，可单独跑测试）。

等于把整条抖音原文存进了本地。现在的口径是"只取结构化特征与哈希"：

    1. 白名单字符：只留中文/字母/数字/基本标点，emoji、颜文字、URL、换行全砍；
    2. 硬黑名单：营销、导流、绝对化话术命中即整条丢弃，不进账本；
    3. 只存 hash + 长度 + 话题词（tags）：正文一个字都不落地。

她还照样能说"昨晚刷到一堆模电期末的东西"——靠的是 tags，不是原文。
"""
from __future__ import annotations

import hashlib
import re
from typing import Any

_TITLE_NOISE = re.compile(r"[^\u4e00-\u9fffA-Za-z0-9，。！？、：；“”‘’（）《》…—·%\s]")
_TAG_RAW = re.compile(r"#([^#\s，。！？、：;；]{1,12})")
_TITLE_BLACK = (
    "最便宜", "最划算", "最好", "最强", "第一名", "全网第一", "必看", "必买", "必备",
    "点击", "戳链接", "链接在", "加微信", "私信我", "私信领", "直播间", "优惠", "券后",
    "领取", "限时", "限量", "免费领", "下单", "购买", "秒杀", "抢购", "包邮", "代购",
    "发财", "暴富", "月入", "躺赚", "副业", "引流", "刷单",
)


def clean_title(raw: Any) -> str:
    """把一条 DOM 标题洗成可判断的短句；洗不出来或命中黑名单返回空串。
"""
    s = str(raw or "")
    s = re.sub(r"https?://\S+", " ", s)
    s = re.sub(r"@\S+", " ", s)
    s = s.replace("\n", " ")
    s = _TITLE_NOISE.sub(" ", s)
    s = re.sub(r"\s+", " ", s).strip()
    if len(s) < 2:
        return ""
    s = s[:60]
    if any(w in s for w in _TITLE_BLACK):
        return ""
    return s


def title_tags(*raws: Any) -> list:
    """从原始文案里抽 #话题 词（也过白名单与黑名单），最多 5 个。
"""
    out, seen = [], set()
    for raw in raws:
        for m in _TAG_RAW.findall(str(raw or "")):
            g = _TITLE_NOISE.sub("", m).strip()
            if not (2 <= len(g) <= 8) or g in seen:
                continue
            if any(w in g for w in _TITLE_BLACK):
                continue
            seen.add(g)
            out.append(g)
            if len(out) >= 5:
                return out
    return out


def title_hash(text: str) -> str:
    """标题指纹：sha1 前 12 位。同一条视频反复刷到，靠它去重。
"""
    return hashlib.sha1(str(text or "").encode("utf-8")).hexdigest()[:12]


def item_tags(it: Any, limit: int = 5) -> list:
    """一条 material 里她能引用的语义线索。

    titles 原文，读的时候现场洗一遍——不为了兼容把原文再落地一次。

"""
    if not isinstance(it, dict):
        return []
    tags = [str(x).strip() for x in (it.get("tags") or []) if str(x).strip()]
    if tags:
        return tags[:limit]
    out, seen = [], set()
    for raw in (it.get("titles") or []):
        c = clean_title(raw)
        if not c or c in seen:
            continue
        seen.add(c)
        out.append(c[:12])
        if len(out) >= limit:
            break
    return out


def item_brief(it: Any, limit: int = 3) -> list:
    """这一屏真正写在屏幕上的话（旧记录没有 briefs 就用 tags 顶）。

    让她事后说得出"我看到的是《独处真好 作息自由…》"，而不是"我看到治愈"。

"""
    if not isinstance(it, dict):
        return []
    briefs = [str(x).strip() for x in (it.get("briefs") or []) if str(x).strip()]
    if briefs:
        return briefs[:limit]
    return item_tags(it, limit)


def item_hint(it: Any, limit: int = 5) -> str:
    """把一条 material 压成一句能读的线索，如「模电、期末」；没有就空串。
"""
    tags = item_brief(it, limit)
    return "、".join(tags) if tags else ""


def screen_entry(sc: dict, now_ts: int) -> dict:
    """把一次抓到的屏幕转成落盘结构：只留 id / hash / tags，不留原文。
"""
    look = (sc or {}).get("look") or {}
    raw_titles = [str(t) for t in ((sc or {}).get("titles") or [])][:12]
    hashes = []
    for t in raw_titles:
        c = clean_title(t)
        if not c:
            continue
        hashes.append({"h": title_hash(c), "n": len(c)})
    return {
        "at": int(now_ts),
        "kind": "feed" if not (sc or {}).get("by_tab") else "search",
        "shot": (sc or {}).get("name") or "",
        "ids": [str(x) for x in ((sc or {}).get("ids") or [])][:12],
        "title_hashes": hashes[:12],
        "title_n": len(hashes),
        "tags": title_tags(*raw_titles) if raw_titles else [],
        "texts": [str(t) for t in (look.get("texts") or [])][:80],
    }
