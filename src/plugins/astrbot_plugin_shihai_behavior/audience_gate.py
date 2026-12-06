"""SBP-1 受话人闸门纯函数（第 7 章 / 不变式 I6）。

判定三类：
1. act=meta 的多人群发 → 拦
2. E1 指示词（硬证据）指向单数受话人 → 拦
3. E2 语用 + E3 上下文 同时成立（软证据）→ 拦

设计纪律：宁可漏放，不可误杀。E2/E3 必须同时成立才拦。
"""

import re

# E1：指示词（双人指称 / 单方立场 / 回溯指称）
E1_PATTERNS = [
    r"跟你一起", r"跟你讲", r"跟你说", r"跟你解释", r"跟你交代",
    r"你让我", r"你让我说", r"你说过", r"你刚才", r"你刚说",
    r"你上次", r"咱俩", r"我们俩",
    r"我这边", r"向你", r"回答你", r"告诉你", r"跟你说过",
    # 亲密指向：这类话只对一个人成立，扔进多人群里就是错位（SBP_D6 实测漏放）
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
    """粗判受话人：owner / group-all / unknown。"""
    t = text or ""
    if is_meta(t) or hit_e1(t):
        return "owner"
    if hit_e2(t) and from_owner:
        return "owner"
    return "group-all"


def gate(text, target_kind="group", target_size=4, act=None):
    """发送前闸门。

    返回 {"ok": True} 或 {"ok": False, "code", "hint"}。
    """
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
    """把私语改写成公开话（保守改写，不做语义重写）。

    只处理最明显的三处：我这边→我 / 跟你→（删除）/ 你让我→让我
    """
    t = text or ""
    t = re.sub(r"我这边", "我", t)
    t = re.sub(r"跟你", "跟你们", t)
    t = re.sub(r"你让我", "让我", t)
    t = re.sub(r"咱俩", "咱们", t)
    return t
