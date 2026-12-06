# -*- coding: utf-8 -*-
"""本地 ASR：faster-whisper 语音转文字。

替代云端 MiMo ASR，完全本地运行，不花 token。
模型：Whisper small（~500MB，中文效果好，CPU 可跑）

QQ 收到的语音是 Silk v3（tencent 封装，文件头 ``\\x02#!SILK_V3``）。faster-whisper
底层走 PyAV/ffmpeg，而 ffmpeg 不认识 silk，直接喂进去会解码失败、静默返回空。
所以这里先用 ``pysilk.decode`` 解成 16bit/24kHz/单声道 PCM，包成 wav 再转写。
（实测：7.26 秒的 QQ silk 解码 0.01 秒，转写 2 秒。）
"""
from __future__ import annotations

import io
import logging
import os
import tempfile
import time
import threading
import wave
from typing import Any, Callable, Optional

logger = logging.getLogger("shihai_asr")

_model = None
_model_lock = None

# QQ / 微信语音的 silk 头：tencent 带 v3 标记，也有不带 \x02 的老版本
_SILK_HEADS = (b"\x02#!SILK_V3", b"#!SILK_V3")


def _get_lock():
    global _model_lock
    if _model_lock is None:
        import threading

        _model_lock = threading.Lock()
    return _model_lock


def _load_model():
    """懒加载模型，首次调用时下载（~500MB）。CPU 上约 44 秒，务必放到线程里跑。"""
    global _model
    if _model is not None:
        return _model
    try:
        os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")
        with _get_lock():
            if _model is not None:  # 等锁期间可能已经被别的线程加载好
                return _model
            from faster_whisper import WhisperModel

            logger.info("[asr] 加载 Whisper small 模型（CPU 模式）...")
            # RTX 5060 新架构 cuBLAS 不兼容，先用 CPU
            _model = WhisperModel("small", device="cpu", compute_type="int8")
            logger.info("[asr] Whisper 模型加载完成")
        return _model
    except Exception as exc:  # noqa: BLE001 - 加载失败只降级，不能打断对话
        logger.error(f"[asr] 模型加载失败: {exc}")
        return None


def warm_up() -> bool:
    """启动时预热模型。调用方应丢到线程里跑，别卡事件循环。"""
    return _load_model() is not None


def get_model():
    """把已加载（或正在加载）的模型对象交出去，给 asr_local 复用。

    为什么要共享：asr.py 和 asr_local.py 原先各持一份 WhisperModel，等于
    small 模型在内存里存了两份（各约 500MB），而且启动预热加载的是前者的
    那一份、真正做识别的是后者的那一份 —— 预热完全白做，第一条语音照样
    现拉 40 多秒。两边统一到一个单例上，内存减半，预热才真的有意义。
    """
    return _load_model()


def _looks_silk(data: bytes) -> bool:
    head = bytes(data[:10])
    return any(head.startswith(h) for h in _SILK_HEADS)


def _silk_to_wav(silk_bytes: bytes):
    """Silk v3 -> 24kHz/16bit/单声道 wav，返回临时文件路径；失败返回 None。

    调用方负责删除返回的文件。
    """
    try:
        import pysilk

        pcm = io.BytesIO()
        pysilk.decode(io.BytesIO(silk_bytes), pcm, 24000)
        raw = pcm.getvalue()
        if not raw:
            logger.warning("[asr] silk 解码结果为空")
            return None
        tmp = tempfile.NamedTemporaryFile(prefix="shihai_asr_", suffix=".wav", delete=False)
        tmp.close()
        with wave.open(tmp.name, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(24000)
            w.writeframes(raw)
        return tmp.name
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"[asr] silk 解码失败: {type(exc).__name__} {exc}")
        return None


def _run_whisper(path: str) -> str:
    model = _load_model()
    if model is None:
        return ""
    try:
        segments, _info = model.transcribe(path, language="zh", beam_size=5)
        text = " ".join(seg.text.strip() for seg in segments).strip()
        if text:
            logger.info(f"[asr] 转写: {os.path.basename(path)} -> {text[:80]}")
        return text
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"[asr] 转写失败 {path}: {type(exc).__name__} {exc}")
        return ""


def transcribe_bytes(audio_bytes: bytes, suffix: str = ".mp3") -> str:
    """直接转语音字节流（QQ 语音常常只给 base64）。silk 自动解码。"""
    if not audio_bytes:
        return ""
    if _looks_silk(audio_bytes):
        wav = _silk_to_wav(audio_bytes)
        if not wav:
            return ""
        try:
            return _run_whisper(wav)
        finally:
            try:
                os.unlink(wav)
            except Exception:  # noqa: BLE001
                pass
    tmp = tempfile.NamedTemporaryFile(prefix="shihai_asr_", suffix=suffix, delete=False)
    try:
        tmp.write(audio_bytes)
        tmp.close()
        return _run_whisper(tmp.name)
    finally:
        try:
            os.unlink(tmp.name)
        except Exception:  # noqa: BLE001
            pass


def transcribe(audio_path: str) -> str:
    """把语音文件转成文字。silk/amr/mp3/wav 都吃，失败返回空字符串。"""
    if not audio_path or not os.path.isfile(audio_path):
        return ""
    try:
        with open(audio_path, "rb") as f:
            head = f.read(10)
        if _looks_silk(head):
            with open(audio_path, "rb") as f:
                data = f.read()
            return transcribe_bytes(data)
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"[asr] 读文件失败 {audio_path}: {type(exc).__name__} {exc}")
        return ""
    return _run_whisper(audio_path)


def analyze_acoustics(audio_bytes: bytes, suffix: str = ".mp3") -> dict:
    """声学刺激提取（§9）：ASR 之外提取语速、能量、停顿，转化为情绪刺激。

    返回：
        text: str  转写文字
        speed: float  语速（字/秒），正常约 4-5
        energy: float  能量（RMS 0-1），0.5 为正常
        pause_ratio: float  停顿占比（0-1），越高越犹豫/难过
        emotion_hint: str  声学特征推断的情绪提示（给 prompt 用）
    """
    if not audio_bytes:
        return {"text": "", "speed": 0.0, "energy": 0.0, "pause_ratio": 0.0, "emotion_hint": ""}

    # 先解码成 wav（silk 需要）
    wav_path = None
    if _looks_silk(audio_bytes):
        wav_path = _silk_to_wav(audio_bytes)
        if not wav_path:
            return {"text": "", "speed": 0.0, "energy": 0.0, "pause_ratio": 0.0, "emotion_hint": ""}
    else:
        tmp = tempfile.NamedTemporaryFile(prefix="shihai_ac_", suffix=suffix, delete=False)
        tmp.write(audio_bytes)
        tmp.close()
        wav_path = tmp.name

    try:
        model = _load_model()
        if model is None:
            return {"text": "", "speed": 0.0, "energy": 0.0, "pause_ratio": 0.0, "emotion_hint": ""}

        # 转写 + 拿 word-level 时间戳
        segments, info = model.transcribe(wav_path, language="zh", beam_size=5, word_timestamps=True)
        seg_list = list(segments)
        text = " ".join(seg.text.strip() for seg in seg_list).strip()

        # 语速：总字数 / 总时长
        total_duration = info.duration or 1.0
        char_count = len(text.replace(" ", ""))
        speed = char_count / total_duration if total_duration > 0 else 0.0

        # 能量：从 wav 算 RMS
        energy = 0.0
        try:
            import wave as wave_mod
            import struct
            with wave_mod.open(wav_path, "rb") as w:
                frames = w.readframes(w.getnframes())
                n = w.getnframes()
                ch = w.getnchannels()
                sw = w.getsampwidth()
                if sw == 2:
                    samples = struct.unpack(f"<{n * ch}h", frames)
                    # RMS
                    sum_sq = sum(s * s for s in samples) / len(samples)
                    energy = (sum_sq ** 0.5) / 32768.0  # 归一化到 0-1
        except Exception:
            pass

        # 停顿占比：segment 之间的间隔 / 总时长
        pause_ratio = 0.0
        if len(seg_list) >= 2:
            pauses = 0.0
            for i in range(len(seg_list) - 1):
                gap = seg_list[i + 1].start - seg_list[i].end
                if gap > 0.3:  # 超过 0.3 秒才算停顿
                    pauses += gap
            pause_ratio = pauses / total_duration if total_duration > 0 else 0.0

        # 情绪提示：声学特征推断
        hints = []
        if speed > 6.0:
            hints.append("语速偏快，可能有点着急或兴奋")
        elif speed < 3.0:
            hints.append("语速偏慢，可能有点累或难过")
        if energy > 0.3:
            hints.append("音量偏大，情绪比较激动")
        elif energy < 0.1:
            hints.append("音量偏小，可能没什么力气")
        if pause_ratio > 0.3:
            hints.append("停顿比较多，可能在犹豫或心情不好")
        emotion_hint = "；".join(hints) if hints else "语气正常"

        return {
            "text": text,
            "speed": round(speed, 1),
            "energy": round(energy, 2),
            "pause_ratio": round(pause_ratio, 2),
            "emotion_hint": emotion_hint,
        }
    finally:
        try:
            if wav_path:
                os.unlink(wav_path)
        except Exception:
            pass


# =============================================================================
# 本地离线识别（原 modules/asr_local.py，2026-12-04 并入本文件）
#
# 同一个能力的两条后端：上面是 whisper（联网/通用），这里是 faster-whisper
# 本地 CPU 推理（断网可用、延迟稳定）。合并前后者只被 voice.py 引用，
# 却单独占一个模块名，目录里看不出「语音识别只有一处」。
# 对外名字：set_logger / available / transcribe_with_meta / transcribe_local / warmup
# =============================================================================

_PROMPT_SIMPLIFIED = "以下是普通话语音转写，请全部使用简体中文。"
_DEFAULT_MODEL = "small"
_DEFAULT_COMPUTE = "int8"

_fw_lock = threading.Lock()
_fw_model: Any = None
_fw_model_key: Optional[str] = None
_fw_logger: Optional[Callable[[str], None]] = None
# faster-whisper 的模型对象不适合并发调用：两条语音同时进来会互相干扰，
# 因此推理整体串行化；单条 5 秒语音约 2 秒，排队可接受。
_infer_lock = threading.Lock()
# 别把 32 个核都吃掉，留出 CPU 给 QQ 协议端和其他插件
_CPU_THREADS = 4


def set_logger(fn: Optional[Callable[[str], None]]) -> None:
    """由插件注入 logger.info，脚本里可不设。"""
    global _fw_logger
    _fw_logger = fn


def _log(msg: str) -> None:
    if _fw_logger is None:
        return
    try:
        _fw_logger(msg)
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
    global _fw_model, _fw_model_key
    key = f"{model_size}|{compute_type}"
    if _fw_model is not None and _fw_model_key == key:
        return _fw_model
    # 先看 asr.py 那边有没有现成的小模型：启动预热加载的正是它。不共享的话
    # 同一个 small 模型会在这里再吃一遍 500MB 和 40 多秒加载，预热完全落空。
    if model_size == _DEFAULT_MODEL and compute_type == _DEFAULT_COMPUTE:
        try:
            from . import asr as _asr
            shared = _asr.get_model()
            if shared is not None:
                _fw_model = shared
                _fw_model_key = key
                _log("[asr_local] 复用 asr 已加载的 small 模型，跳过重复加载")
                return _fw_model
        except Exception:  # noqa: BLE001 - 拿不到就自己加载，不是错误
            pass
    with _fw_lock:
        if _fw_model is not None and _fw_model_key == key:
            return _fw_model
        from faster_whisper import WhisperModel

        t0 = time.time()
        _fw_model = WhisperModel(
            model_size, device="cpu", compute_type=compute_type,
            cpu_threads=_CPU_THREADS, num_workers=1,
        )
        _fw_model_key = key
        _log(f"[asr_local] 模型 {model_size}({compute_type}) 就绪，加载 {time.time() - t0:.2f}s")
    return _fw_model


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


def transcribe_local(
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
