"""SBP-1 净化纯函数：双端去污（第 8.8 节 / 附录 C）。

关键纪律：
- 出站（写上下文前）与入站（读历史时）都必须调用，缺一无效。
- assistant 文本清空后写 "……"，不写空串。
- 只剥"像独白的括号"，不剥正文里有意义的补充说明（含中文且短、成对、跨行允许）。
"""

import re

# 时间锚：〔11-21 12:24〕、［11-21 12:24］、[11-21 12:24]（方括号只在含日期时间时处理）
_STAMP = re.compile(
    r"[〔［\[]\s*\d{1,2}[-/月]\d{1,2}[日]?\s*[ T]?\d{1,2}[:：]\d{1,2}(?:[:：]\d{1,2})?\s*[〕］\]]"
)
# 孤立括号行：整行只有一个或一对括号（12:29 她发过一条只有一个「）」）
_LONE_PAREN_LINE = re.compile(r"(?m)^[ \t]*[（()）]{1,2}[ \t]*$")
# 未闭合的行首左括号行（整行到行尾都没闭合）
_UNCLOSED_HEAD = re.compile(r"(?m)^[ \t]*（[^（）\n]*$")

_MAX_PAREN = 400          # 单个括号块长度上限（设计 8.8）


def _strip_paren_blocks(text):
    """扫描式剥离成对括号独白。

    规则：
    - 全角 （...） 一律候选；半角 (...) 需含至少一个汉字才候选（避免误伤英文缩写与代码）。
    - 块长 ≤ 400 字；跨行允许。
    - 括号嵌套时按最外层处理。
    """
    out = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch in "（(" :
            close = "）" if ch == "（" else ")"
            depth = 1
            j = i + 1
            start = i
            while j < n and (j - start) <= _MAX_PAREN:
                if text[j] == ch:
                    depth += 1
                elif text[j] == close:
                    depth -= 1
                    if depth == 0:
                        break
                j += 1
            if j < n and depth == 0:
                inner = text[start + 1:j]
                # 半角括号要求含中文才剥
                take = True
                if ch == "(" and not re.search(r"[\u4e00-\u9fff]", inner):
                    take = False
                if take:
                    i = j + 1
                    continue
            # 没闭合或判定不剥，原样保留当前字符
            out.append(ch)
            i += 1
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def sanitize_meta_lines(text):
    """完整净化：时间锚 + 成对括号独白 + 未闭合行首括号行 + 孤立括号行。

    顺序有讲究：成对括号必须先剥（它支持跨行）。若先跑行级规则，
    跨行独白的第一行会被单独砍掉，剩下「很多）」这样的尾巴留在正文里
    —— 12:29 那条就是这样漏出来的。
    """
    if not text:
        return ""
    t = str(text)
    t = _STAMP.sub("", t)
    t = _strip_paren_blocks(t)
    t = _UNCLOSED_HEAD.sub("", t)
    t = _LONE_PAREN_LINE.sub("", t)
    # 清掉因删除留下的空行与行首空白（剥括号后常留一行空白）
    t = re.sub(r"[ \t]+\n", "\n", t)
    t = re.sub(r"\n[ \t]*\n+", "\n", t)
    return t.strip()


def sanitize_or_ellipsis(text, placeholder="……"):
    """出站写上下文用：清空则给占位符，避免空 assistant 行。"""
    t = sanitize_meta_lines(text)
    return t if t else placeholder


def has_contamination(text):
    """是否含污染标记（供探针统计用）。"""
    if not text:
        return False
    t = str(text)
    if _STAMP.search(t):
        return True
    if "（" in t or "(" in t:
        return len(_strip_paren_blocks(t)) < len(t)
    return False
