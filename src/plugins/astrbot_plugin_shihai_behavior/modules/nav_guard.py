"""群名导航两道小闸（2026-11-21）。

实测 15:22 那一轮：她一轮里调了 4 次 list_my_groups——空参数一次、再用
「软创赛实验场景1」「场景2」「场景3」各一次。旧编号还在她嘴里，四次调用就是
拿编号去换一个名字。代价：清单进上下文 4 份（+4,273 token），命中率掉到 54.5%。

这里只做纯函数级的两件事，不碰发送链路：
  1) 认出「场景N」这类作废编号，并在同一个回答里顺手给出正确名字（不驳回、不猜）；
  2) 同一轮里用**相同参数**再问一次，直接回「刚给过」，不再重复吐一遍。
"""

from __future__ import annotations

import re

NUM_SCENE = re.compile(r"场景\s*[0-9一二三四五六七八九十]+")
SEEN_ATTR = "_sb_nav_seen"


def stale_number(scene: str) -> str:
    """输入里带「场景N」就返回那段原文，否则空串。"""
    m = NUM_SCENE.search(str(scene or ""))
    return m.group(0) if m else ""


def teach(hit: str, right_name: str) -> str:
    """把作废编号就地换成正确名字，一句话说完，不占第二次往返。"""
    if not hit:
        return ""
    return "（「%s」这套编号已经作废，以后直接说「%s」。）" % (hit, right_name or "群名")


def repeat_args(event, keyword: str, scene: str) -> bool:
    """同一轮里参数一模一样地再调一次 → True（应回「刚给过」）。"""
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
