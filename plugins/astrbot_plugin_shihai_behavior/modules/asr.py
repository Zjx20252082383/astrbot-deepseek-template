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
import threading
import wave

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
