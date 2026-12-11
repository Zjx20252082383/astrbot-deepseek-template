"""主动消息生成与投递（论文 §13.1：Behavior API → Platform Adapter）。

输入 = 人设一句 + 意图包 I_t + 简短固定指令，别无其他；
输出 = 一句要发给鑫鑫的话，经 context.send_message 投递。
"""

from __future__ import annotations

import asyncio
import random
from typing import List, Optional

from astrbot.api import logger
from astrbot.api.event import MessageChain
from astrbot.api.message_components import File, Image, Plain, Record

DEFAULT_TEXT_PROMPT = "（把你此刻想对鑫鑫说的话说出来）"

# 单个气泡的最大字数：超过就继续往下切
BUBBLE_MAX_LEN = 20
# 一句话说完再换气泡：单句（到句号/问号/感叹号为止）不超过这个长度就整句放一个气泡，
# 不因为它超过 20 字就退到逗号处腰斩。2026-11-16 鑫鑫："她话说一半，就不要跳另一个泡泡"
BUBBLE_SOFT_MAX = 60
# 句末停点（优先在这里断）
_SENT_END = "。！？；!?;"
# 软停点（句末点太稀疏时退而求其次）。不含冒号：冒号是时间“18:05”的内部符号，
# 当断点会把时间腰斩成“18:”+“05”
_SOFT_END = "，、,，"
# 单字语气词不单独成泡，并进前一条
_STRAY = set("嗯啊呀哦呢吧哈嘛嘿噢诶欸")


def _greedy(line: str, max_len: int, stop_chars: str) -> List[str]:
    """贪心：攒到 max_len 附近，在最近一个停点处断。"""
    out: List[str] = []
    buf = ""
    last_stop = -1
    for ch in line:
        buf += ch
        if ch in stop_chars:
            last_stop = len(buf)
        if len(buf) >= max_len and last_stop > 0:
            out.append(buf[:last_stop])
            buf = buf[last_stop:]
            last_stop = -1
    if buf.strip():
        out.append(buf)
    return out


def _hard(line: str, max_len: int) -> List[str]:
    return [line[i:i + max_len] for i in range(0, len(line), max_len)]


def _split_line(line: str, max_len: int) -> List[str]:
    if len(line) <= max_len:
        return [line]
    result: List[str] = []
    # 先按句末点切：一句话说完整才进下一个气泡。
    # 单句只要没超过 BUBBLE_SOFT_MAX 就原样保留，不再退到逗号处腰斩；
    # 只有单句本身长得离谱，才在软停点说、最后才等长硬切。
    for seg in _greedy(line, max_len, _SENT_END):
        if len(seg) <= BUBBLE_SOFT_MAX:
            result.append(seg)
            continue
        for seg2 in _greedy(seg, BUBBLE_SOFT_MAX, _SOFT_END):
            if len(seg2) <= BUBBLE_SOFT_MAX:
                result.append(seg2)
            else:
                result.extend(_hard(seg2, BUBBLE_SOFT_MAX))
    return result


def split_bubbles(text: str, max_len: int = BUBBLE_MAX_LEN) -> List[str]:
    """把一段文本拆成多个短气泡。

    换行先成为天然边界（空行丢弃），超长行再按句读/软停点切；
    每个气泡内部都不含换行，单字语气词并入前一条。
    """
    bubbles: List[str] = []
    for raw in str(text or "").split("\n"):
        line = raw.strip()
        if not line:
            continue
        bubbles.extend(_split_line(line, max_len))
    merged: List[str] = []
    for b in bubbles:
        # 独立气泡里结尾的逗号/顿号显得多余，去掉；句末点保留
        piece = b.strip().rstrip(_SOFT_END).strip()
        if not piece:
            continue
        if len(piece) == 1 and piece in _STRAY and merged:
            merged[-1] = merged[-1] + piece
        else:
            merged.append(piece)
    if not merged:
        fallback = str(text or "").strip()
        return [fallback] if fallback else []
    return merged


class ProactiveSender:
    # 主动开口的错峰开关：True = 忙时段（08:00–22:00）不生成、不开口，全攒到闲时；
    # False = 照旧，白天也会主动说话。
    # 默认 **False** 是有意为之：主动消息 11-19 实测只有 0.0211 元/天，错峰最多省
    # 0.01 元；但代价是白天她变哑巴——早晨问候、临时想起的事都没了，这是人格的一部分，
    # 不该为了半分钱悄悄改掉。要省就把这个常量打开，改之前先确认接受"白天不主动"。
    PROACTIVE_QUIET_ONLY = False

    def __init__(self, context, owner_qid: str, platform_id: str):
        self.context = context
        self.owner_qid = owner_qid
        self.platform_id = platform_id
        self.last_send_error = ""   # 最近一次发送失败原文，供调用方判断能否重试
        # 归档回调：主动说的话也要进 transcript，否则她下次根本不知道自己说过
        # 这句。2026-11-19 鑫鑫抓到的就是这个问题——她突然说"想发条抖音"，
        # 下一轮问她"你刚说什么"，她答不上来。签名 (text: str) -> Awaitable|None。
        self.archiver = None
        # 最近对话的取用回调：主动开口前要知道刚才在聊什么，否则说出来的话
        # 一定是脱节的。签名 () -> list[dict]，元素含 role/content/ts。
        self.recent_reader = None
        # 通道解析回调：签名 () -> str（unified_msg_origin）。空串则退回静态目标。
        # 由 main 在构造后挂上 modules/channels.py 的 primary_target。
        self.target_resolver = None

    @property
    def target(self) -> str:
        """主动开口发到哪：先问通道登记表，再退回静态的 QQ 私聊。

        2026-12-09 起主通道换成网页聊天（webchat），QQ 是附加渠道。
        这里保留静态目标只为兜底——登记表里一个通道都没有时（冷启动、
        还没人说过话），原来那条 QQ 私聊路径仍然是最可能到达的。
        """
        resolver = getattr(self, "target_resolver", None)
        if callable(resolver):
            try:
                got = str(resolver() or "").strip()
                if got:
                    return got
            except Exception:  # noqa: BLE001 - 解析失败不许拦住开口
                pass
        return f"{self.platform_id}:FriendMessage:{self.owner_qid}"

    async def generate(self, provider, system: str,
                       prompt: str = DEFAULT_TEXT_PROMPT) -> str:
        if self.PROACTIVE_QUIET_ONLY:
            try:
                from modules import quiet_hours as _qh
                if _qh.is_peak():
                    return ""
            except Exception:  # noqa: BLE001 - 闸门异常不许拖垮开口链路
                pass
        resp = await provider.text_chat(
            prompt=prompt,
            system_prompt=system,
        )
        text = ""
        if resp is not None:
            for attr in ("result_chain", "completion_text"):
                v = getattr(resp, attr, None)
                if v:
                    text = v.get_plain_text() if hasattr(v, "get_plain_text") else str(v)
                    if text.strip():
                        break
        return (text or "").strip().strip('"“”').strip()

    async def _send_chain(self, chain: MessageChain, target: str = "") -> bool:
        try:
            ok = await self.context.send_message(target or self.target, chain)
            if ok is False:
                raise RuntimeError("send_message 返回 False")
            self.last_send_error = ""
            return True
        except Exception as e:  # noqa: BLE001
            # 记下失败原文：调用方要能区分「超时但已落地」和「根本没发出去」。
            # retcode=100（send reply timed out）属于前者——重试就等于发两遍。
            self.last_send_error = f"{type(e).__name__}: {e}"
            logger.warning(f"[识海行为] 发送失败: {type(e).__name__} {e}")
            return False

    async def send(self, text: str, gap_range=(0.8, 1.5), single: bool = False,
                   kind: str = "", target: str = "") -> bool:
        """投递文本：拆成多个短气泡逐条发，气泡间随机停顿。

        single=True 时整条一次性发出，不拆泡——晨间简报这类"一条正式通知"
        用它：分泡时若第 2 个气泡被风控拒，前一个已经落地，外层重试会把
        整条再发一遍，对方就看到两遍开头（11-15 08:33 retcode=100 那次）。

        第二个参数必须是 MessageChain：context.send_message 的签名是
        (session, message_chain: MessageChain)，传 str 会一路到适配器再抛
        AttributeError（'str' object has no attribute 'chain'）。所以这里不
        保留 str 兜底——它从来不可能成功，只会把真正的失败原因盖成一条
        无意义的 AttributeError（11-13 07:38 那次承诺没发出去就是这么盖掉的）。
        """
        bubbles = [text] if single else split_bubbles(text)
        ok_all = True
        for i, bubble in enumerate(bubbles):
            if i > 0:
                # 像真人逐句发，也避免一口气刷屏被风控
                await asyncio.sleep(random.uniform(*gap_range))
            ok = await self._send_chain(
                MessageChain(chain=[Plain(text=bubble)]), target=target)
            ok_all = ok_all and ok
            if ok:
                await self._archive(bubble, kind)
        if not ok_all:
            logger.warning(f"[识海行为] 分泡投递有未成功项，target={self.target}")
        return ok_all

    async def _archive(self, text: str, kind: str = "") -> None:
        """让主动发出的每一句话都落到 transcript。失败只记日志，不影响发送。

        kind 用来区分"我自己发的日报"之类的主动内容：原来是 text，
        回读时跟别人说的话分不开（2026-12-03 鑫鑫指出的第 3 条）。
        """
        fn = self.archiver
        if fn is None:
            return
        try:
            try:
                ret = fn(text, kind)
            except TypeError:      # 老归档函数只吃一个参数
                ret = fn(text)
            if asyncio.iscoroutine(ret):
                await ret
        except Exception as e:  # noqa: BLE001 - 归档失败不能影响出话
            logger.warning(f"[识海行为] 主动消息归档失败: {type(e).__name__} {e}")

    async def send_image(self, path, caption: str = "") -> bool:
        chain = [Image.fromFileSystem(str(path))]
        if caption:
            chain.append(Plain(text=caption))
        return await self._send_chain(MessageChain(chain=chain))

    async def send_record(self, path, name: str = "", as_record: bool = False) -> bool:
        if as_record:
            return await self._send_chain(
                MessageChain(chain=[Record.fromFileSystem(str(path))]))
        return await self._send_chain(
            MessageChain(chain=[File(name=name or "cover.mp3", file=str(path))]))

    async def send_chain(self, chain, target: str = "") -> bool:
        """投递一条已拼好的消息链：没有 event 的后台作业走这个口子。"""
        return await self._send_chain(chain, target=target)
