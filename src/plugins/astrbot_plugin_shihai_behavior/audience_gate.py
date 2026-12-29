"""群消息受话人闸门。

meta 自述、E1 单数指称直接拦；E2 私聊语境必须和 E3 回应语气同时成立才拦。
宁可漏放，不可误杀。E1/E2/E3 对应下面三组正则。
"""

import re

# E1：指示词（双人指称 / 单方立场 / 回溯指称）
E1_PATTERNS = [
    r"跟你一起", r"跟你讲", r"跟你说", r"跟你解释", r"跟你交代",
    r"你让我", r"你让我说", r"你说过", r"你刚才", r"你刚说",
    r"你上次", r"咱俩", r"我们俩",
    r"我这边", r"向你", r"回答你", r"告诉你", r"跟你说过",

    r"我想你", r"好想你", r"想你了", r"抱抱你", r"亲你一下", r"爱你哦",
]
_E1 = re.compile("|".join(E1_PATTERNS))

# meta：系统自述 / 自我复盘 / 解释自己的行为
META_PATTERNS = [
    r"我的记忆", r"我的工具", r"我的配置",
    r"我[^，。！？]{0,3}发错", r"我[^，。！？]{0,3}记错", r"我[^，。！？]{0,3}搞混",
    r"我刚才那句", r"我上一条", r"说到底是", r"我下次", r"以后我只",
    r"我这边查到", r"我的设定",
]
_META = re.compile("|".join(META_PATTERNS))

# E2：语用层——引用只有私聊才知道的信息（弱证据，需配 E3）
E2_PATTERNS = [
    r"你昨天说", r"你上次说", r"你刚才说", r"那个事", r"那件事",
    r"你跟我说的", r"咱们说的",
]
_E2 = re.compile("|".join(E2_PATTERNS))

# E3：上下文——本轮指令来自 owner 且文本是对该指令的回应
E3_PATTERNS = [r"那(我|就)", r"好的我", r"行我", r"我知道了", r"我这就"]
_E3 = re.compile("|".join(E3_PATTERNS))


def is_meta(text):
    return bool(_META.search(text or ""))


def hit_e1(text):
    return bool(_E1.search(text or ""))


def hit_e2(text):
    return bool(_E2.search(text or ""))


def hit_e3(text):
    return bool(_E3.search(text or ""))


def addressee_guess(text, from_owner=True):
    """粗判受话人：命中 meta/E1，或 owner 发来的 E2，都算 owner，否则 group-all。"""
    t = text or ""
    if is_meta(t) or hit_e1(t):
        return "owner"
    if hit_e2(t) and from_owner:
        return "owner"
    return "group-all"


def gate(text, target_kind="group", target_size=4, act=None):
    """发送前闸门，返回 {"ok": True} 或带 code/hint 的拦截结果。"""
    t = text or ""
    multi_group = (target_kind == "group" and int(target_size or 0) > 1)

    if act == "meta" or (multi_group and is_meta(t)):
        return {
            "ok": False,
            "code": "meta-in-group",
            "hint": "这是对鑫鑫说的话，群里的人不需要听。要回他就在私聊里直接说。",
        }

    if multi_group and hit_e1(t):
        return {
            "ok": False,
            "code": "private-addressee",
            "hint": "这句是跟鑫鑫说的话，群里的其他人不在这个语境里。要回他就在私聊里说。",
        }

    if multi_group and hit_e2(t) and hit_e3(t):
        return {
            "ok": False,
            "code": "private-addressee-soft",
            "hint": "这句在接私聊里的话，直接发群里别人看不懂。要发的话我改一版公开说的？",
        }

    return {"ok": True}


def strip_second_person(text):
    """保守替换第二人称措辞，不做语义重写。"""
    t = text or ""
    t = re.sub(r"我这边", "我", t)
    t = re.sub(r"跟你", "跟你们", t)
    t = re.sub(r"你让我", "让我", t)
    t = re.sub(r"咱俩", "咱们", t)
    return t
