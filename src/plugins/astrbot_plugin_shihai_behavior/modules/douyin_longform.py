# -*- coding: utf-8 -*-
"""抖音长文成稿的待批草稿。

和 douyin_idea 的分工：那边存“我想发点什么”的一句话念头，供 post_douyin 比对
有没有跑题；这里存已经写好的 300~600 字成稿，等鑫鑫确认后照原文发布，确认轮
不再让模型重写。当前只保留一篇待发稿（主动长文有冷却和反重复，不会并发多篇）。
"""
from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path
from typing import Any, Dict, Optional

# 与 draw.DOUYIN_DESC_MAX 对齐，存储层只防失控；篇幅由生成 prompt 控制。
CAPTION_MAX = 3000
TITLE_MAX = 20
# 成稿不含已合成的视频，只是文案和配图路径，比一次性发布草稿活得久。
MAX_AGE_H = 72.0

# 整句就是许可才认。长句（“我想发抖音但还没写完”）不自动确认，交给对话模型，
# 因为发布是不可逆的公开动作，宁可多问一句。
_APPROVE = re.compile(
    r"^(?:嗯+|好的?|行|可以|确认|ok)?[，,。\s]*"
    r"(?:那就|就|直接)?(?:确认发布|同意发布|发布吧|发出去|发抖音|发这条|发吧|发布|发)"
    r"[呀啊哦啦!！。~\s]*$",
    re.IGNORECASE,
)
_DISCARD = re.compile(r"(不发了|别发了|先不发|取消发布|放弃发布|删掉这篇|把草稿删)")


def _data_root() -> Path:
    try:
        from astrbot.core.utils.astrbot_path import get_astrbot_plugin_data_path
        return Path(get_astrbot_plugin_data_path())
    except Exception:  # noqa: BLE001 - 单测/离线没有 AstrBot
        env = os.environ.get("SHIHAI_PLUGIN_DATA")
        if env:
            return Path(env)
        # modules/douyin_longform.py → 仓库根/data/plugin_data
        return Path(__file__).resolve().parents[4] / "data" / "plugin_data"


def _path() -> Path:
    base = _data_root() / "shihai"
    base.mkdir(parents=True, exist_ok=True)
    return base / "douyin_long_draft.json"


def _atomic_write(data: Dict[str, Any]) -> None:
    p = _path()
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, p)


def is_approval_text(text: str) -> bool:
    """这句话是不是在明确说“发”。仅靠短语匹配，调用方还必须确认存在待批草稿。"""
    body = str(text or "").strip()
    if not body or len(body) > 20:
        return False
    return bool(_APPROVE.match(body))


def is_discard_text(text: str) -> bool:
    body = str(text or "").strip()
    if not body or len(body) > 30:
        return False
    return bool(_DISCARD.search(body))


def save_draft(caption: str, title: str = "", anchor: str = "",
               image: str = "", source: str = "proactive_post",
               now: Optional[float] = None) -> Optional[Dict[str, Any]]:
    """存一篇待批长文。正文为空返回 None；超长截断并在 truncated 标记。"""
    body = str(caption or "").strip()
    if not body:
        return None
    truncated = False
    if len(body) > CAPTION_MAX:
        body = body[:CAPTION_MAX]
        truncated = True
    title = str(title or "").strip()[:TITLE_MAX]
    draft = {
        "id": "lf_%d" % int(now or time.time()),
        "ts": float(now or time.time()),
        "title": title,
        "caption": body,
        "anchor": str(anchor or "").strip()[:200],
        "image": str(image or "").strip(),
        "source": str(source or ""),
        "status": "pending",
        "truncated": truncated,
        "approved_at": 0.0,
        "last_error": "",
    }
    try:
        _atomic_write(draft)
    except OSError:
        return None
    return draft


def load_draft(max_age_h: float = MAX_AGE_H) -> Dict[str, Any]:
    """取未发布/未放弃且未过期的草稿；没有返回空 dict。approved 也保留。"""
    try:
        data = json.loads(_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict) or data.get("status") in ("published", "discarded"):
        return {}
    caption = str(data.get("caption") or "").strip()
    ts = float(data.get("ts") or 0)
    if not caption or not ts:
        return {}
    if max_age_h and time.time() - ts > max_age_h * 3600:
        return {}
    return data


def approve(now: Optional[float] = None) -> Optional[Dict[str, Any]]:
    draft = load_draft()
    if not draft:
        return None
    draft["status"] = "approved"
    draft["approved_at"] = float(now or time.time())
    try:
        _atomic_write(draft)
    except OSError:
        return None
    return draft


def mark_error(message: str) -> None:
    """发布失败时把原因挂回草稿，草稿保留以便照原文重试。"""
    draft = load_draft()
    if not draft:
        return
    draft["last_error"] = str(message or "")[:300]
    try:
        _atomic_write(draft)
    except OSError:
        pass


def clear_draft() -> None:
    try:
        _path().unlink(missing_ok=True)
    except OSError:
        pass


def preview_text(draft: Dict[str, Any]) -> str:
    """发给鑫鑫核对的预览。不暴露内部 id，结尾给确定的两个口令。"""
    title = str(draft.get("title") or "").strip()
    caption = str(draft.get("caption") or "").strip()
    head = f"《{title}》\n" if title else ""
    image_note = "已配好一张图。" if str(draft.get("image") or "").strip() else "发布时会按内容配图。"
    return (
        f"这篇长文我先存成抖音草稿了（{len(caption)} 字），还没有发。{image_note}"
        "视频配音只念开头一句背景，全文放在作品描述里。\n\n"
        f"{head}{caption}\n\n"
        "回「发」我就照这篇发抖音（可能还要你给一次短信验证码）；"
        "回「不发了」就把草稿扔掉。"
    )


def request_block(user_text: str) -> str:
    """确认轮注入 system 的强发指令；非确认轮或无草稿返回空串。

    只在鑫鑫这句明确是“发”的时候把全文摊给模型，并先把草稿置为 approved。
    draw.post_douyin 还会以 approved 草稿原文回填一次，模型临场改写也发不出去。
    """
    draft = load_draft()
    if not draft or not is_approval_text(user_text):
        return ""
    if draft.get("status") not in ("pending", "approved"):
        return ""
    if draft.get("status") != "approved":
        draft = approve() or draft

    caption = str(draft.get("caption") or "")
    title = str(draft.get("title") or "").strip()
    anchor = str(draft.get("anchor") or "").strip()
    image = str(draft.get("image") or "").strip()

    title_line = (
        f"title 原样填：{title}\n" if title
        else "title 传空字符串，发布层会从正文首句派生，不要自己另起标题。\n"
    )
    if image:
        image_line = f"media_path 用这张已选好的图：{image}\n"
    else:
        image_line = "没有现成配图：用 draw_prompt 按由头画一张，不要引用参考图以外的旧图凑数。\n"

    return (
        "\n【鑫鑫已确认发这篇抖音长文】本轮直接调用 post_douyin，"
        "不要改写、扩写、缩写或换题。\n"
        f"mode 固定为 \"video\"；{title_line}"
        "caption 必须原样使用下面正文（含分段换行）；\n"
        f"{image_line}"
        "lead_text 传空字符串：配音由发布流程只取开头一句背景，"
        "绝不能把整篇长文当配音念。\n"
        f"anchor 填：{anchor or '这篇长文本身'}\n"
        "——正文开始——\n"
        f"{caption}\n"
        "——正文结束——\n"
        "若工具返回冷却、等待短信验证码或 profile 被占用，把那句提示如实转给鑫鑫，"
        "不要回复成已经发布成功。"
    )


def discard_block(user_text: str) -> str:
    """鑫鑫说“不发了”时清稿，并给模型一句确认指令；其余返回空串。"""
    if not is_discard_text(user_text):
        return ""
    if not load_draft():
        return ""
    clear_draft()
    return (
        "\n【抖音长文草稿已放弃】鑫鑫明确说不发了，本地草稿已删除。"
        "用一两句自然的话确认即可，不要调用 post_douyin，也别再复述这篇内容。"
    )


def mark_published(published_caption: str) -> bool:
    """发布成功后按正文一致性清稿；普通短视频（正文不同）不会误清长稿。"""
    draft = load_draft()
    if not draft or draft.get("status") != "approved":
        return False
    target = str(draft.get("caption") or "")
    actual = str(published_caption or "")
    if not target or not actual:
        return False

    compact_t = re.sub(r"\s+", "", target)
    compact_a = re.sub(r"\s+", "", actual)
    same_head = bool(compact_t and compact_a
                     and compact_t[:240] == compact_a[:240])
    similar = False
    if not same_head:
        try:
            from .douyin_idea import overlap  # 同模块目录，离线测试也可导入
            similar = overlap(target[:800], actual[:800]) >= 0.9
        except Exception:  # noqa: BLE001 - 相似度不可用时只认严格前缀
            similar = False
    if same_head or similar:
        clear_draft()
        return True
    return False
