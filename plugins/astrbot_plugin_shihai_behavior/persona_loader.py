"""人格提示词的本地加载器。

仓库里只保留「模板人格」：真实人格提示词属于个人隐私，不进公开仓库。
部署方在本机放一份 JSON（默认 data/config/shihai_persona.local.json）：

    {
      "persona_base": "<QQ / 聊天侧人格提示词>",
      "voice_prompt": "<TTS 音色风格提示词>"
    }

该文件位于 data/ 下，已被 .gitignore 排除。找不到文件或字段为空时，
调用方回退到 persona_loader 里的模板文案。
"""

from __future__ import annotations

import json
from pathlib import Path

# 模板人格：只描述通用行为边界，不包含任何具体身份、称呼或关系设定
TEMPLATE_PERSONA = (
    "你是一个陪伴型对话助手，有自己的情绪与记忆，说话自然口语化。"
    "发言要短：一次只说一两句，不写小作文、不罗列、不解释多余的话；"
    "一条消息里不要换行，长内容拆成几条短消息分别发。"
)

TEMPLATE_VOICE_PROMPT = (
    "用自然、亲切的口语朗读，语速随情绪轻微变化，停顿真实，不要匀速的机器人朗读。"
)


def _local_persona_path() -> Path:
    """data/config/shihai_persona.local.json（与本插件配置同目录）。"""
    try:
        from astrbot.core.utils.astrbot_path import get_astrbot_plugin_data_path

        return Path(get_astrbot_plugin_data_path()).parent.parent / "config" / "shihai_persona.local.json"
    except Exception:  # pragma: no cover - 兼容非 AstrBot 运行环境
        return Path(__file__).parent / "persona.local.json"


def load_local_persona() -> dict:
    """读本地人格文件；缺失或损坏时返回空 dict（调用方用模板）。"""
    try:
        p = _local_persona_path()
        if p.exists():
            data = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
    except Exception:
        pass
    return {}


def persona_base() -> str:
    return str(load_local_persona().get("persona_base") or "").strip() or TEMPLATE_PERSONA


def voice_prompt() -> str:
    return str(load_local_persona().get("voice_prompt") or "").strip() or TEMPLATE_VOICE_PROMPT
