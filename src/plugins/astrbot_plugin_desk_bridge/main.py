"""桌宠桥：把桌面桌宠发来的话，当成鑫鑫在 QQ 私聊里发的一条消息送进 AstrBot。

思路：不另开一条 webchat 会话，而是构造 AiocqhttpMessageEvent 直接塞进 AstrBot 的
事件队列。这样它和手打消息共享同一个 unified_msg_origin（qq:FriendMessage:<qid>），
上下文、人设、记忆全都在同一条线上。

回复由 on_decorating_result 钩子截获，回传给桌宠本地端口；QQ 那边照常发（能连上的话）。
再顺手做一次极短的情绪分类（独立调用、不污染会话），给桌宠换表情用。
"""

import asyncio
import random
import re
import time
import uuid

import aiohttp

from astrbot.api import AstrBotConfig, logger
from astrbot.api.event import AstrMessageEvent, filter
from astrbot.api.message_components import Image, Plain
from astrbot.api.platform import AstrBotMessage, MessageMember, MessageType
from astrbot.api.star import Context, Star, register
from astrbot.core.platform.sources.aiocqhttp.aiocqhttp_message_event import (
    AiocqhttpMessageEvent,
)

PLUGIN_NAME = "astrbot_plugin_desk_bridge"
MOOD_LIST = ["calm", "happy", "love", "sulk", "sleepy", "confused",
             "surprised", "stare", "proud", "excited", "drool", "sad"]
MOOD_GUIDE = (
    "- calm｜平静温和、日常陪伴、没什么起伏\n"
    "- happy｜轻松开心、被逗笑\n"
    "- love｜撒娇、亲近、心疼、说甜话\n"
    "- sulk｜赌气、吃醋、假装生气、被冷落\n"
    "- sleepy｜困、累、想睡、打哈欠\n"
    "- confused｜没听懂、疑惑、摸不着头脑\n"
    "- surprised｜意外、被吓一跳、不敢相信\n"
    "- stare｜无语、审视、嫌弃、“你确定？”\n"
    "- proud｜得意、被夸、小小炫耀\n"
    "- excited｜兴奋、跃跃欲试、欢呼\n"
    "- drool｜馋、想吃、被好东西吸引\n"
    "- sad｜难过、委屈、失落、被伤到"
)


BUBBLE_SPLIT_CHARS = 220    # 超过这个长度就当她是在写小作文，整段一条发
MAX_DESK_BUBBLES = 4


def _split_bubbles(text: str) -> list:
    """按 QQ 那边的节奏把她的一段话拆成几条气泡。

    先认换行，再认句末标点；整段太长（>220 字）说明不是分节奏，原样一条；
    拆出的条数超过 4 条，前 3 条保留节奏，多出来的并入最后一条 —— 都是几条短
    句，不会因为拆分把她的话切碎成十几条。
    """
    t = (text or "").strip()
    if not t:
        return []
    if len(t) > BUBBLE_SPLIT_CHARS:
        return [t]
    parts = [c.strip() for c in re.split(r"\n+", t) if c.strip()]
    if len(parts) == 1:
        parts = [c.strip() for c in
                 re.findall(r"[^。！？!?…]+[。！？!?…]+|[^。！？!?…]+$", t)
                 if c.strip()]
    if len(parts) > MAX_DESK_BUBBLES:
        head = parts[:MAX_DESK_BUBBLES - 1]
        head.append("".join(parts[MAX_DESK_BUBBLES - 1:]))
        return head
    return parts or [t]


@register(PLUGIN_NAME, "鑫鑫", "桌面桌宠 ⇄ QQ 私聊共用一条上下文", "1.0.0")
class DeskBridge(Star):
    def __init__(self, context: Context, config: AstrBotConfig | None = None):
        super().__init__(context)
        self.config = config or {}
        # 上一轮的脸：情绪有惯性，分类时当先验用，别一句换一张
        self._last_mood = ""
        context.register_web_api(
            f"/{PLUGIN_NAME}/chat", self.web_chat, ["POST"],
            "桌宠发一句话（注入 QQ 私聊上下文）",
        )
        context.register_web_api(
            f"/{PLUGIN_NAME}/ping", self.web_ping, ["GET"], "桌宠桥探活",
        )
        logger.info("[desk_bridge] 已加载：/api/%s/chat", PLUGIN_NAME)

    # ---------- HTTP ----------
    async def web_ping(self):
        return {"status": "ok", "plugin": PLUGIN_NAME}

    async def web_chat(self):
        from quart import request as qrequest  # 延迟导入，避免插件加载期报错

        try:
            body = await qrequest.get_json(force=True, silent=True) or {}
        except Exception:
            body = {}

        text = str(body.get("text") or "").strip()
        image_path = str(body.get("image_path") or "").strip() or None
        qid = str(body.get("qid") or self.config.get("owner_qid") or "").strip()
        platform_id = str(
            body.get("platform_id") or self.config.get("platform_id") or "qq"
        ).strip()
        reply_url = str(body.get("reply_url") or "").strip() or None
        nickname = str(body.get("nickname") or "鑫鑫")

        if not text and not image_path:
            return {"status": "error", "message": "text 和 image_path 都是空的"}
        if not qid:
            return {"status": "error", "message": "缺少 owner_qid"}

        inst = self.context.get_platform_inst(platform_id)
        if inst is None:
            return {"status": "error", "message": f"平台实例 {platform_id} 不在线"}
        if not hasattr(inst, "commit_event"):
            return {"status": "error", "message": f"平台 {platform_id} 不支持事件注入"}

        bot = inst.get_client() if hasattr(inst, "get_client") else None

        abm = AstrBotMessage()
        abm.self_id = str(self.config.get("bot_qid") or "")
        abm.sender = MessageMember(user_id=qid, nickname=nickname)
        abm.type = MessageType.FRIEND_MESSAGE
        abm.session_id = qid
        abm.message_id = uuid.uuid4().hex
        abm.timestamp = int(time.time())
        abm.message_str = text
        abm.message = []
        abm.raw_message = {"desk_bridge": True}
        if text:
            abm.message.append(Plain(text=text))
        if image_path:
            abm.message.append(Image(file=image_path))

        try:
            event = AiocqhttpMessageEvent(
                message_str=text,
                message_obj=abm,
                platform_meta=inst.meta(),
                session_id=qid,
                bot=bot,
            )
        except Exception as e:
            logger.exception("[desk_bridge] 构造事件失败: %s", e)
            return {"status": "error", "message": f"构造事件失败: {e}"}

        event._desk_bridge = {"reply_url": reply_url,
                              "stream": bool(body.get("stream"))}
        inst.commit_event(event)
        # 兜底：万一后面的插件把结果吞了/转成语音，装饰钩子里没文本可取，
        # 40 秒后用 LLM 原始回复补发一次（_desk_sent 保证不会重复）
        if reply_url:
            asyncio.create_task(self._fallback(event, reply_url, 40))
        logger.info(
            "[desk_bridge] 注入完成 umo=%s image=%s reply_url=%s",
            event.unified_msg_origin, bool(image_path), reply_url,
        )
        return {
            "status": "ok",
            "unified_msg_origin": event.unified_msg_origin,
            "session_id": qid,
        }

    # ---------- 截获回复 ----------
    @filter.on_llm_response()
    async def remember_llm_text(self, event: AstrMessageEvent, resp):
        """先记住模型原始回复，防止后面被改成语音/清空文本。

        工具轮不记：那一轮的 completion_text 常常是「（伸手去看一眼…）」这种
        动作描写，记下来会把真正的回答顶掉（桌面端就只收到一句动作）。
        """
        if not getattr(event, "_desk_bridge", None):
            return
        try:
            if getattr(resp, "tools_call_name", None) or getattr(resp, "tools_call_args", None):
                return
        except Exception:
            pass
        try:
            text = (getattr(resp, "completion_text", "") or "").strip()
        except Exception:
            text = ""
        if text:
            event.set_extra("_desk_last_text", text)

    @filter.on_decorating_result()
    async def capture_result(self, event: AstrMessageEvent):
        info = getattr(event, "_desk_bridge", None)
        if not info:
            return
        # 2026-11-23：这里有第二个 result。她一轮里常先出半句「先看他屏幕一眼」，
        # 调完工具再出真正的答案 —— 那是**另一个 result**，会再进一次本钩子。
        # 原来靠 _desk_sent 直接 return，第二个 result 既没回传手机，也没被 mute，
        # 于是最终答案原样从 QQ 出去了（App 停在半句，QQ 收全）。现在：每一段都
        # 处理，用「已回传文本」去重，并且无论是否已回传都要拦住 QQ 出口。
        sent_texts = list(event.get_extra("_desk_sent_texts") or [])
        text = ""
        result = event.get_result()
        if result is not None and getattr(result, "chain", None):
            for comp in result.chain:
                if isinstance(comp, Plain):
                    text += comp.text
        text = text.strip()
        # 分泡拆出去的后续气泡：一律并进这一条回传，绝不让它们走平台出口
        extra = list(event.get_extra("_shihai_extra_bubbles") or [])
        if extra:
            event.set_extra("_shihai_extra_bubbles", [])
            merged = " ".join(str(x).strip() for x in extra if str(x).strip())
            if merged:
                text = (text + " " + merged).strip() if text else merged
        if not text:
            text = str(event.get_extra("_desk_last_text") or "").strip()
        # 她刚发的贴纸/表情：手机看不到 QQ，得随这次回传一起送过去
        sticker_path = str(event.get_extra("_desk_sticker_path") or "").strip()
        sticker_note = str(event.get_extra("_desk_sticker_note") or "").strip()
        # 先拦 QQ 出口：bridge 事件不管这段有没有可回传内容，都不许往 QQ 发。
        if bool(self.config.get("mute_qq", True)):
            try:
                if result is not None and getattr(result, "chain", None):
                    result.chain.clear()
            except Exception as e:  # noqa: BLE001 - 清不掉就照旧发 QQ
                logger.warning("[desk_bridge] 屏蔽 QQ 外发失败: %s", e)
        if not text and not sticker_path and not sticker_note:
            logger.info("[desk_bridge] 装饰阶段没有可回传文本（可能被改成语音）")
            return
        if text and text in sent_texts:
            logger.info("[desk_bridge] 这段已回传过，跳过重复：%s", text[:24])
            return
        if text:
            sent_texts.append(text)
            event.set_extra("_desk_sent_texts", sent_texts[-8:])
        event.set_extra("_desk_sent", True)
        # 爱分几句说的习惯要保住：第 1 条立刻回传，其余按 QQ 的节奏补回手机。
        # 补发一律走 reply_url（extra=true，只进聊天记录），绝不走 QQ 出口 ——
        # 2026-11-22 就是这儿漏的：behavior 的分泡对 QQ 事件生效、对手机事件被
        # 整段合成一条，反过来当场「多发一条」又直接 context.send_message 去了 QQ。
        # 只对 App 的流式模式分泡：桌宠走的是同步回包，它只认整段，拆了会只剩首条。
        stream = bool((info or {}).get("stream"))
        bubbles = _split_bubbles(text) if stream else ([text] if text else [])
        first = bubbles[0] if bubbles else text
        rest = bubbles[1:] if bubbles else []
        asyncio.create_task(self._deliver(info.get("reply_url"), first,
                                          sticker_path, sticker_note,
                                          str(getattr(event, "message_str", "") or "")[:120],
                                          rest))

    async def _fallback(self, event, reply_url, delay):
        await asyncio.sleep(delay)
        if event.get_extra("_desk_sent"):
            return
        text = str(event.get_extra("_desk_last_text") or "").strip()
        if not text:
            return
        event.set_extra("_desk_sent", True)
        logger.info("[desk_bridge] 装饰钩子没发声，用 LLM 原文补一条回传")
        await self._deliver(reply_url, text)

    @staticmethod
    def _sticker_payload(path: str) -> dict:
        """把贴纸读成 base64 塞进回传体；读不出来就返回空。"""
        if not path:
            return {}
        try:
            import base64
            import os
            if not os.path.isfile(path):
                return {}
            if os.path.getsize(path) > 4 * 1024 * 1024:
                return {}
            with open(path, "rb") as fh:
                raw = fh.read()
            mime = "jpeg" if raw[:3] == b"\xff\xd8\xff" else "png"
            return {"sticker": {
                "b64": base64.b64encode(raw).decode(),
                "mime": mime,
                "name": os.path.basename(path)}}
        except Exception as e:  # noqa: BLE001
            logger.warning("[desk_bridge] 贴纸读出失败: %s", e)
            return {}

    async def _deliver(self, reply_url, text, sticker_path="", sticker_note="",
                       context_line="", extra_bubbles=()):
        mood = await self._classify_mood(text, context_line, self._last_mood)
        if mood:
            # 只在她真的换了脸时才更新基准，判断失败就沿用上一张
            self._last_mood = mood
        if not reply_url:
            return
        payload = {"text": text, "mood": mood}
        if sticker_note:
            payload["sticker_note"] = sticker_note
        if sticker_path:
            payload.update(self._sticker_payload(sticker_path))
        try:
            timeout = aiohttp.ClientTimeout(total=8)
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.post(reply_url, json=payload) as resp:
                    await resp.text()
                logger.info("[desk_bridge] 回传桌宠 ok mood=%s", mood)
                # 后面几条气泡：等首条先到（不然手机上是倒序），再按说话节奏一条条补。
                # extra=true 表示「只进聊天记录」，服务端不会拿它去抢等待槽。
                for bubble in extra_bubbles:
                    body = str(bubble or "").strip()
                    if not body:
                        continue
                    await asyncio.sleep(random.uniform(0.8, 1.4))
                    try:
                        async with session.post(
                                reply_url, json={"text": body, "mood": None,
                                                 "extra": True}) as resp2:
                            await resp2.text()
                    except Exception as e:  # noqa: BLE001 - 单条失败不影响后面
                        logger.warning("[desk_bridge] 补发气泡失败: %s", e)
        except Exception as e:
            logger.warning("[desk_bridge] 回传桌宠失败: %s", e)

    async def _classify_mood(self, text, context_line="", prev=""):
        """这一句话配哪张脸。prev 是她上一轮的脸：情绪有惯性，没明显转向就别换。"""
        try:
            provider = self.context.get_using_provider()
            if provider is None:
                return None
            prev_line = ""
            if prev:
                prev_line = (
                    f"她现在挂着的脸是 {prev}。情绪有惯性："
                    "除非这一句明显偏到别的情绪，否则输出 same（保持这张脸不动）。\n"
                )
            prompt = (
                "下面是小满刚说出的一句话，判断她说这句话时的表情。\n\n"
                + prev_line
                + "可选标签（id｜适用场景）：\n"
                + MOOD_GUIDE
                + "\n- same｜和上一轮一样，不用换脸\n"
                + "\n\n对照示例（像这种话就别再给 calm）：\n"
                "- 「气是有一点，不过不是冲你」→ sulk（带着气在说，只是没发火）\n"
                "- 「下午你那边安静得像没人在」→ sad（在抱怨被冷落）\n"
                "- 「我一直在这儿待着」→ love（在强调自己在等他）\n"
                "- 「哈哈你猜对了」→ happy\n"
                "- 「哦？还有这种事」→ surprised\n"
                "- 「困……我先眯一会儿」→ sleepy\n"
                "- 「哈哈什么呢，我心里反倒有点悬着」→ 她在逗你，不是疑惑 → happy（别给 confused）\n"
                "- 「总算对了，这回不用再折腾了」→ 松一口气 + 小抱怨 → happy 或 sulk，不算生气\n\n"
                "规则：\n"
                "1. 以她这句话的语气为主；对方的上一句只用来判断她是在回应什么；\n"
                "2. 句子里带问号≠confused：她常常是在反问、逗你，看语气别看得出标点；\n"
                "3. 说「总算/折腾/你倒好」这类轻微抱怨≠生气，有火气才是 sulk；\n"
                "4. 同一段对话里连着几句情绪没大变，就一路 same，别一句换一张脸；\n"
                "5. 有 prev 时优先考虑 same；没明显转向就 same；\n"
                "6. 必须从 12 个 id 或 same 里选一个；只输出那个词，不要标点、不要引号、不要解释；\n"
                "7. calm 只留给真正平静、没什么起伏的话；百分之九十的句子都带着情绪。\n\n"
                + (f"对方上一句：{context_line}\n" if context_line else "")
                + f"她说的话：{text[:600]}"
            )
            resp = await provider.text_chat(
                prompt=prompt,
                system_prompt="你只输出一个英文 id（或 same），不要任何其他文字。",
                contexts=[],
            )
            out = (getattr(resp, "completion_text", "") or str(resp)).strip().lower()
            first = re.split(r"[^a-z]+", out)
            for token in first:
                if token == "same":
                    return prev or None
                if token in MOOD_LIST:
                    return token
            for mood in MOOD_LIST:
                if re.search(rf"\b{mood}\b", out):
                    return mood
        except Exception as e:
            logger.warning("[desk_bridge] 情绪判断失败: %s", e)
        return None
