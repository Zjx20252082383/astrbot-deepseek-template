"""文本去污：时间戳、括号块、未闭合或孤立的括号行。

出站写上下文前和入站读历史时都要调用；清空后用省略号占位，不写空串。
括号块的具体剥除规则见 _strip_paren_blocks。
"""

import re

_STAMP = re.compile(
    r"[〔［\[]\s*\d{1,2}[-/月]\d{1,2}[日]?\s*[ T]?\d{1,2}[:：]\d{1,2}(?:[:：]\d{1,2})?\s*[〕］\]]"
)
# 孤立括号行：整行只有一个或一对括号
_LONE_PAREN_LINE = re.compile(r"(?m)^[ \t]*[（()）]{1,2}[ \t]*$")
# 未闭合的行首左括号行（整行到行尾都没闭合）
_UNCLOSED_HEAD = re.compile(r"(?m)^[ \t]*（[^（）\n]*$")

_MAX_PAREN = 400          # 单个括号块长度上限

# 短括号块里的客观信息：编号、出处、链接、文件名、版本、作品名。
# 命中就不当独白剥——取件码（6-4-311）、（详见表3）被删是实际误伤。
_KEEP_PAREN = re.compile(
    r"https?://|www\."                                  # 链接
    r"|\d{1,4}-\d{1,4}-\d{1,4}"                         # 取件码/分段编号 6-4-311
    r"|(?:详见|参见|参考|来源|引自|摘自)[^，。；）]{0,20}"  # 引用引导
    r"|(?:图|表)\s*\d+|第[0-9一二三四五六七八九十百]+[章节页条部分]"  # 图表/章节
    r"|\b(?:ISBN|DOI|CVE)\b|v?\d+\.\d+(?:\.\d+)*"       # 文献/漏洞/版本号
    r"|[A-Za-z0-9_.-]+\.(?:py|js|ts|json|md|txt|apk|exe|zip|png|jpe?g|gif|csv|xlsx?|docx?)\b"
    r"|《[^》]{1,30}》"                                  # 作品名
)
_KEEP_PAREN_MAX = 80     # 豁免只给短块；长段独白即使贴了编号也照剥


def _strip_paren_blocks(text):
    """剥离成对括号块。

    全角（...）直接候选；半角 (...) 需含至少一个汉字，以免误伤英文缩写和代码。
    块长不超过 400 字、允许跨行；嵌套时按最外层处理。
    """
    out = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch in "（(":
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
                if take and len(inner) <= _KEEP_PAREN_MAX and _KEEP_PAREN.search(inner):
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
    """依次去时间戳、成对括号、未闭合行首括号和孤立括号行。

    成对括号必须先剥（它支持跨行）；先跑行级规则会把跨行块的首行单独砍掉，
    留下残尾。
    """
    if not text:
        return ""
    t = str(text)
    t = _STAMP.sub("", t)
    t = _strip_paren_blocks(t)
    t = _UNCLOSED_HEAD.sub("", t)
    t = _LONE_PAREN_LINE.sub("", t)
    # 清掉删除后留下的行尾空白和连续空行
    t = re.sub(r"[ \t]+\n", "\n", t)
    t = re.sub(r"\n[ \t]*\n+", "\n", t)
    return t.strip()


def sanitize_or_ellipsis(text, placeholder="……"):
    """出站写上下文用：净化后为空就给占位符，避免空 assistant 行。"""
    t = sanitize_meta_lines(text)
    return t if t else placeholder


def has_contamination(text):
    """是否仍含时间戳或可剥离括号块，供探针统计。"""
    if not text:
        return False
    t = str(text)
    if _STAMP.search(t):
        return True
    if "（" in t or "(" in t:
        return len(_strip_paren_blocks(t)) < len(t)
    return False
