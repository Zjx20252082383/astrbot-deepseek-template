"""作废的「场景N」编号就地换新名；同轮同参重复调用只回「刚给过」。"""

from __future__ import annotations

import re

NUM_SCENE = re.compile(r"场景\s*[0-9一二三四五六七八九十]+")
SEEN_ATTR = "_sb_nav_seen"


def stale_number(scene: str) -> str:
    m = NUM_SCENE.search(str(scene or ""))
    return m.group(0) if m else ""


def teach(hit: str, right_name: str) -> str:
    if not hit:
        return ""
    return "（「%s」这套编号已经作废，以后直接说「%s」。）" % (hit, right_name or "群名")


def repeat_args(event, keyword: str, scene: str) -> bool:
    sig = (str(keyword or "").strip(), str(scene or "").strip())
    try:
        seen = getattr(event, SEEN_ATTR, None)
        if seen is None:
            seen = set()
            setattr(event, SEEN_ATTR, seen)
        if sig in seen:
            return True
        seen.add(sig)
    except Exception:  # noqa: BLE001 - 记不上就放行，宁可多吐一次
        return False
    return False


REPEAT_HINT = ("刚刚这一轮已经用同样的参数给过你群清单了，照上面那份原样抄；"
               "不要再用「场景1/2/3」这类作废编号去试。")
