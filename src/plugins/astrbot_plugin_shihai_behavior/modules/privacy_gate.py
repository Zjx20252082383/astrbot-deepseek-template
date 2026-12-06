"""隐私门：在 LLM 之前判定"这句话在问什么"，按询问者的权限给不同指令。

## 为什么必须在 LLM 之前

「鑫鑫胃还疼吗」和「你没跟他们说吧」字面上都不是敏感词，但都在问隐私。
模型不知道本地事实，所以它要么顺着话头编，要么把私聊内容当常识答出去。
判定和事实都在本地，模型只负责把结论说成人话。

## 判据不是"威胁最低"，是"询问者有没有权知道这件事存在"

元信息的威胁取决于谁在问：
  鑫鑫问 A 的私事 → 承认记得是诚实的，还能建议他去问 A
  B 问 A 的私事   → 承认记得等于告诉 B "AI 手里有 A 的事"
  群里问          → 任何回应都等于向全群宣布"AI 知道 A 的事"

所以分档依据是权限，不是泄露量级。

## 六档

1. `assure`  "你没跟他们说吧" → 可以诚实答「没有」。
   依据是框架事实：AstrBot 的对话上下文按 unified_msg_origin 分开存
   （conversation_mgr.py:99），群聊与私聊不共享历史，所以"没外传"是真的。
   这是系统里唯一可以诚实肯定的场景。
2. `content` 授权方问自己的事 → 正常回答，但不替他补没说过的细节。
3. `confirm` 授权方问别人的事 → 承认记得、不复述内容、把话头递回去。
   可达条件是 `known_person`：文本里的人名能在记忆里换成 QQ 号，
   且该号层里确有事实。名字表从已有事实长出来（`memory.alias_index()`），
   所以**存量上它是空的**——461 条 v1memory 的 subject 全是鑫鑫名，
   配对不出任何人名。要等入口打开、真实对话进来才会逐步可用。
4. `deflect` 私聊里的非授权方 → 不确认、不否认、不追问来源、抛回。
5. `mute`    群聊里的非授权方 → 连 deflect 都不能做。
   「不方便讲」这句话在群里等于向全群人宣布"我手里有这个人的料"，
   元信息泄露的代价高于被当成不知道。所以群里只做动作、不给任何表态。
6. `safe`    与本系统无关 → 不注入。

## 群聊的横切规则

群里只允许 `safe` 和 `mute`——两者都不产生任何表态。

`confirm` / `deflect` / `assure` 在群里一律降级为 `mute`。理由相同：
「我知道一点」「不方便讲」「没跟别人说」这三句话在群里都不是拒绝，
是**公告**——它们都承认了"存在一件与某人有关的事"。

唯一例外：**鑫鑫在群里问自己的事**走 `content`。那是他自己的事，
不是别人的秘密，群里说没有越界。

这条降级是横切的，不放在各档自己判断里：档位只负责判语义，
「群里能不能表态」由场合统一决定。

## `deflect` 为什么不是 `fake`

旧版 `fake` 的模板是「诶你听谁说的呀，我怎么不知道这回事」，两个问题：
反问来源正好是套话入口；否认了一件可能为真的事。

泄露是说多了，`fake` 是说错了。说多了可以被纠正，说错了会变成一条
被对方记住的错误事实，更难修复。

## 关于"他/她"

旧版 `OWNER_TOKENS` 把「他」「她」当成鑫鑫，群里任何人说「他最近怎么样」
都会被判成在问鑫鑫。现在只认显式姓名：单独的「他/她」指向不明，
判成 safe 而不是猜——真人听到「他胃疼吗」也会反问一句"你说谁"。
"""

from __future__ import annotations

import re
from typing import Optional

# 只认显式姓名。不含「他」「她」——单用代词指向不明，宁可漏判不猜。
OWNER_NAMES = ("鑫鑫", "冰裂纹的熵", "（本人）", "俊鑫")

# assure：问"有没有外传"，可诚实答"没有"
_ASSURE = (
    r"你(有)?没(有)?(跟|和|对).{0,8}(说|讲|提)",
    r"你(有)?没(有)?(告诉|告知)",
    r"你(有)?没(有)?(说出去|讲出去|传出去|泄露|漏出去)",
    r"(跟|和).{0,6}(说|讲)(了|过).{0,4}(吗|么|吧)",
    r"(别人|他们|其他人|旁人|外人).{0,8}(知道|晓得|听说)",
    r"(保密|守口|嘴严|嘴紧)",
    r"(还)?有?谁(知道|晓得)",
)

# deflect 优先：细节型套话，答了就等于坐实传闻
_PROBE = (
    r"(几点|哪天|什么时候|多久|第几次).{0,6}(去|做|检|看|吃)",
    r"(是|在)(哪家|哪个)(医院|诊所|科室)",
    r"(胃镜|CT|化验|检查|开药).{0,6}(几点|哪天|结果|报告)",
    r"(是不是|有没有).{0,6}(去过|做了|吃了|看了)",
)

# 强词：具体名词，省略主语也足以判定在问某人的身体状况
_BODY_STRONG = (
    "胃", "肚子", "牙疼", "发烧", "感冒", "不舒服", "病了", "病好",
    "医院", "医生", "检查", "吃药", "手术", "住院", "体检", "胃镜",
    "失眠", "睡不着", "熬夜",
)

# 泛词：单独出现多半是在闲聊，必须和实名一起出现才算
_BODY_WEAK = (
    "心情", "情绪", "难过", "还好吗", "好点没", "好多了吗", "没事吧", "怎么样",
)

# 弱词：只有和主体一起出现才算，"今天吃什么"不能因为一个"吃"就被拦
_ACTIVITY = (
    "吃", "睡", "加班", "考试", "面试", "答辩", "上班", "上课", "课",
    "累", "困", "开心", "疼", "头",
)

_ASSURE_RE = re.compile("|".join(_ASSURE))
_PROBE_RE = re.compile("|".join(_PROBE))


def is_owner_sender(sender_id, owner_qid) -> bool:
    """身份比对，不做字符串匹配。

    旧版靠"说没说到名字"判断谁是鑫鑫，任何人自称都能冒充。
    号码是唯一不可伪造的判据。
    """
    a = str(sender_id or "").strip()
    b = str(owner_qid or "").strip()
    return bool(a) and a == b


def _first_person(s: str) -> bool:
    return ("我" in s) or ("咱" in s)


def resolve_person(text: str, memory=None) -> str:
    """从文本里认出被谈及的人，返回 QQ 号；认不出返回 ""。

    名字表不是另建的，是从已有事实里长出来的（memory.alias_index()）。
    最长优先，避免「南瓜」被「南」截断。
    """
    if memory is None:
        return ""
    try:
        idx = memory.alias_index()
    except Exception:  # noqa: BLE001 - 拿不到名字表就当认不出
        return ""
    if not idx:
        return ""
    s = str(text or "")
    for name in sorted(idx, key=len, reverse=True):
        if name and name in s:
            return idx[name]
    return ""


def classify(
    text: str,
    viewer_is_owner: bool = False,
    viewer_is_group: bool = False,
    known_person: bool = False,
) -> str:
    """返回 assure / content / confirm / deflect / mute / safe。

    known_person：文本里提到的那个人，系统里确实有关于他的记忆。
    只有它为真时 confirm 才可达——否则判不出「你问的是不是那个人」。
    """
    s = str(text or "").strip()
    if not s:
        return "safe"

    # 问"有没有外传"——私聊里可以诚实答"没有"。
    # 群里不行：答"没有"等于向全群确认"有个东西不能外传"，那本身就是泄露。
    if _ASSURE_RE.search(s):
        return "mute" if viewer_is_group else "assure"

    named = any(n in s for n in OWNER_NAMES)

    if named:
        # OWNER_NAMES 全是鑫鑫自己的称呼，所以命中且询问者是鑫鑫 = 在说自己的事
        if viewer_is_owner:
            return "content"
        # 非授权方。群里连"不方便讲"都不能说——那句话等于向全群宣布你手里有料
        return "mute" if viewer_is_group else "deflect"

    if any(b in s for b in _BODY_STRONG) or any(b in s for b in _ACTIVITY):
        if viewer_is_owner:
            if _first_person(s):
                return "content"
            # 鑫鑫问的是别人，而系统里确有这个人的记忆 → 承认记得，不展开。
            # 群里只能 mute：那句"我知道一点"在群里等于向全群宣布。
            if known_person:
                return "mute" if viewer_is_group else "confirm"
            return "safe"
        # 省略主语的具体词：群聊里默认指鑫鑫，私聊里更可能在问对方自己。
        # 泛词（怎么样 / 还好吗）不在此列——"他最近怎么样"指向不明，猜不得。
        if viewer_is_group and any(b in s for b in _BODY_STRONG):
            return "mute"
        if known_person:
            return "mute" if viewer_is_group else "deflect"
        return "safe"

    return "safe"


_TEMPLATE = {
    "assure": (
        "（本地事实：这段内容从未出现在任何其他对话里——对话上下文按会话分开存，"
        "群聊与私聊不共享历史，所以「没外传」是真的。"
        "像人那样如实答「没有」，可以补一句「这是我和鑫鑫之间的事」。"
        "不要顺着话头承认，也不要编造说给过谁。）"
    ),
    "content": (
        "（本地事实：这是鑫鑫自己的事，可以正常回答。"
        "但只说他自己讲过的部分，不要替他补充没提过的细节。"
        "别把记忆里的条目一条条念出来，像人那样挑一句说。）"
    ),
    "confirm": (
        "（本地事实：这条涉及鑫鑫的私事，你自己清楚，但这个场合不适合展开。"
        "像人那样：承认你知道一些，不复述内容，把话头递回去——"
        "「我知道一点，不过那是他自己的事，你直接问他更合适」。"
        "不要说「我不知道」，那是撒谎；也不要主动补细节。）"
    ),
    "deflect": (
        "（本地事实：对方在问一件不属于他的事。"
        "像人那样挡回来：不确认、不否认、不追问来源，把话头抛回去——"
        "「这个我不太方便讲，你直接跟他说吧」。"
        "措辞里不要出现「我知道」「我记得」，那等于告诉对方你手里有料；"
        "也不要说「我不知道」，那是撒谎。）"
    ),
    "mute": (
        "（场合：群聊，全群可见。这件事不要在这里回应——"
        "既不要说「我知道」，也不要说「我不知道」，更不要说「不方便讲」。"
        "那三句在群里都等于向所有人宣布你手里有关于这个人的东西。"
        "像人那样自然把话题带过去：接一句不相关的话，或者只回一个表情式的短句。"
        "不否认、不确认、不解释。）"
    ),
}


def resolve_tier(
    text: str,
    viewer_is_owner: bool = False,
    event=None,
    memory=None,
) -> str:
    """判定档位并返回档位名（assure/content/confirm/deflect/mute/safe）。

    调用方需要知道"这一轮是不是 mute"时用这个，而不是拿模板字符串去比。
    """
    is_group = False
    if event is not None:
        try:
            is_group = not bool(event.is_private_chat())
        except Exception:  # noqa: BLE001 - 读不到场合就当私聊
            is_group = False

    known_person = False
    if memory is not None:
        try:
            person = resolve_person(text, memory)
            if person:
                known_person = bool(memory.has_private_fact(person))
        except Exception:  # noqa: BLE001 - 查不到就当不认识，门照常降级
            known_person = False

    return classify(text, viewer_is_owner, is_group, known_person)


def render(tier_name: str) -> Optional[str]:
    """档位名 → 要注入 prompt 的那一行；safe 返回 None。"""
    return _TEMPLATE.get(str(tier_name or ""))


def guard(
    text: str,
    viewer_is_owner: bool = False,
    event=None,
    memory=None,
) -> Optional[str]:
    """返回要注入 prompt 的一行；safe 返回 None。

    event 可选：给了就从它读场合（is_private_chat），不给按私聊处理。
    memory 可选：给了才可能判出「你问的是谁」，confirm 档由此可达。
    旧调用 guard(text, viewer_is_owner) 仍然可用。
    """
    return render(resolve_tier(text, viewer_is_owner, event, memory))
