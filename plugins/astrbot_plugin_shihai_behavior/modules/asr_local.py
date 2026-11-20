"""本地离线语音识别（faster-whisper，CPU 推理）。

设计要点：
1. 纯函数 + 进程内单例，**不依赖 AstrBot**，可以直接被单测/脚本 import 调用；
2. 只做「音频文件 → 文本」，不碰网络、不读配置（参数由调用方传入）；
3. 模型懒加载：第一次真正收到语音才吃 2~4 秒加载成本，之后常驻；
4. 输出强制简体：用 initial_prompt 引导，避免 whisper 出繁体（实测有效）。

用法：
    from .modules.asr_local import transcribe
    text = transcribe("x.wav")            # 阻塞调用，放线程里跑
"""

from __future__ import annotations

import os
import threading
import time
from typing import Any, Callable, Optional

# 简体引导词：实测能把「抖音不用裝,那個我自己就能發」纠成「抖音不用装,那个我自己就能发」
_PROMPT_SIMPLIFIED = "以下是普通话语音转写，请全部使用简体中文。"
_DEFAULT_MODEL = "small"
_DEFAULT_COMPUTE = "int8"

_model_lock = threading.Lock()
_model: Any = None
_model_key: Optional[str] = None
_logger: Optional[Callable[[str], None]] = None
# faster-whisper 的模型对象不适合并发调用：两条语音同时进来会互相干扰，
# 因此推理整体串行化；单条 5 秒语音约 2 秒，排队可接受。
_infer_lock = threading.Lock()
# 别把 32 个核都吃掉，留出 CPU 给 QQ 协议端和其他插件
_CPU_THREADS = 4


def set_logger(fn: Optional[Callable[[str], None]]) -> None:
    """由插件注入 logger.info，脚本里可不设。"""
    global _logger
    _logger = fn


def _log(msg: str) -> None:
    if _logger is None:
        return
    try:
        _logger(msg)
    except Exception:
        pass


def available() -> bool:
    """本地后端是否可用（依赖装没装）。"""
    try:
        import faster_whisper  # noqa: F401
        return True
    except Exception:
        return False


def _get_model(model_size: str, compute_type: str = _DEFAULT_COMPUTE) -> Any:
    global _model, _model_key
    key = f"{model_size}|{compute_type}"
    if _model is not None and _model_key == key:
        return _model
    # 先看 asr.py 那边有没有现成的小模型：启动预热加载的正是它。不共享的话
    # 同一个 small 模型会在这里再吃一遍 500MB 和 40 多秒加载，预热完全落空。
    if model_size == _DEFAULT_MODEL and compute_type == _DEFAULT_COMPUTE:
        try:
            from . import asr as _asr
            shared = _asr.get_model()
            if shared is not None:
                _model = shared
                _model_key = key
                _log("[asr_local] 复用 asr 已加载的 small 模型，跳过重复加载")
                return _model
        except Exception:  # noqa: BLE001 - 拿不到就自己加载，不是错误
            pass
    with _model_lock:
        if _model is not None and _model_key == key:
            return _model
        from faster_whisper import WhisperModel

        t0 = time.time()
        _model = WhisperModel(
            model_size, device="cpu", compute_type=compute_type,
            cpu_threads=_CPU_THREADS, num_workers=1,
        )
        _model_key = key
        _log(f"[asr_local] 模型 {model_size}({compute_type}) 就绪，加载 {time.time() - t0:.2f}s")
    return _model


def transcribe_with_meta(
    file_path: str,
    model_size: str = _DEFAULT_MODEL,
    language: str = "zh",
    beam_size: int = 5,
    max_seconds: float = 90.0,
) -> dict:
    """同 transcribe，但把置信度也带回来。

    为什么要带置信度：whisper 在语音短、口音重、噪声大时会「硬编」出一句
    语法通顺但意思全错的话（实测 "能去提讲一下吗?" 就是 1.8 秒语音硬编出来的）。
    如果下游直接把这句话当用户说的内容去回答，就会答非所问，而且比「没听清，
    再说一遍」糟得多。置信度就是判断该不该硬答的依据。

    Returns:
        {"text": str, "avg_logprob": float, "no_speech_prob": float,
         "duration": float, "cost": float}
        文件不存在/为空时 text 为空串，avg_logprob 为 0.0。
    """
    empty = {"text": "", "avg_logprob": 0.0, "no_speech_prob": 1.0,
             "duration": 0.0, "cost": 0.0}
    if not file_path or not os.path.isfile(file_path):
        _log(f"[asr_local] 文件不存在: {file_path}")
        return empty
    if os.path.getsize(file_path) <= 0:
        _log(f"[asr_local] 空文件: {file_path}")
        return empty

    model = _get_model(model_size)
    t0 = time.time()
    with _infer_lock:
        segs, info = model.transcribe(
            file_path,
            language=None if language in ("", "auto") else language,
            initial_prompt=_PROMPT_SIMPLIFIED,
            vad_filter=True,
            beam_size=beam_size,
            condition_on_previous_text=False,
        )
        parts = []
        logprobs = []
        for seg in segs:
            if max_seconds and seg.start is not None and seg.start > max_seconds:
                break
            parts.append(seg.text or "")
            lp = getattr(seg, "avg_logprob", None)
            if isinstance(lp, (int, float)):
                logprobs.append(float(lp))
    text = "".join(parts).strip()
    dur = getattr(info, "duration", 0) or 0
    cost = time.time() - t0
    rtf = cost / dur if dur else 0
    # 用最短那条的 logprob 更保守：一句硬编出来的胡话往往就藏在一句很低的段里
    avg_lp = min(logprobs) if logprobs else 0.0
    no_speech = 0.0
    try:
        no_speech = float(getattr(info, "no_speech_prob", 0.0) or 0.0)
    except Exception:  # noqa: BLE001
        no_speech = 0.0
    _log(f"[asr_local] {os.path.basename(file_path)} 时长 {dur:.1f}s 耗时 {cost:.2f}s "
         f"RTF={rtf:.2f} lp={avg_lp:.2f} -> {text[:60]}")
    return {"text": text, "avg_logprob": avg_lp, "no_speech_prob": no_speech,
            "duration": float(dur), "cost": cost}


def transcribe(
    file_path: str,
    model_size: str = _DEFAULT_MODEL,
    language: str = "zh",
    beam_size: int = 5,
    max_seconds: float = 90.0,
) -> Optional[str]:
    """把音频转成简体中文文本（只要文字，不要置信度）。

    Args:
        file_path: 本地音频路径（wav/mp3/amr 等，由 av 解码）
        model_size: faster-whisper 模型名，默认 small
        language: 语种，默认 zh
        max_seconds: 只转开头这么多秒，防止一条 5 分钟语音把 CPU 拖死
    Returns:
        识别文本；空/失败返回 None（由调用方决定怎么降级）
    """
    return transcribe_with_meta(
        file_path, model_size, language, beam_size, max_seconds
    )["text"] or None


def warmup(model_size: str = _DEFAULT_MODEL) -> None:
    """可选：启动后预热模型，避免第一条语音等 2~4 秒。"""
    try:
        _get_model(model_size)
    except Exception as exc:
        _log(f"[asr_local] 预热失败: {exc}")
