# -*- coding: utf-8 -*-
"""本地语音链路测试：不重启 AstrBot，直接跑生产代码里的识别与注入逻辑。

覆盖三个断言：
1. asr_local.transcribe 能把真实音频转成简体中文；
2. VoiceMixin._transcribe 在 stt_backend=local 且没有任何 key 时仍然拿到文本；
3. VoiceMixin.on_voice_message 会把转写文本拼进 event.message_str（模型真正读到的字段）。

用法：python scripts/voice_stt_local_test.py
"""
import asyncio
import base64
import os
import sys
import time
import wave

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PLUGIN_DIR = os.path.join(ROOT, "data", "plugins", "astrbot_plugin_shihai_behavior")
sys.path.insert(0, PLUGIN_DIR)

SAMPLE_MP3 = os.path.join(
    ROOT,
    "data", "plugins", "astrbot_plugin_shihai_behavior", "voice_archive",
    "2026-11-19", "tts_1795051551390.mp3",
)
TEST_WAV = os.path.join(ROOT, "ops", "maintenance", "_stt_test_in.wav")

EXPECT_HINT = "下面是用户发的语音转成的文字"


def make_wav(src, dst):
    """把 mp3 转成协议端 get_record(out_format=wav) 风格的文件：16k / 单声道 / 16bit。
"""
    import av
    import numpy as np

    with av.open(src) as c:
        st = c.streams.audio[0]
        res = av.AudioResampler(format="s16", layout="mono", rate=16000)
        with wave.open(dst, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(16000)
            for frame in c.decode(st):
                for f in res.resample(frame):
                    w.writeframes(f.to_ndarray().astype(np.int16).tobytes())
    return dst


class FakeChain(list):
    pass


class FakeMsgObj:
    def __init__(self, chain):
        self.message = chain
        self.message_str = ""


class FakeEvent:
    def __init__(self, chain):
        self.message_obj = FakeMsgObj(chain)
        self.message_str = ""
        self.bot = None

    def get_plain_text(self):
        return self.message_str


def build_fake_voice(cfg, wav_path):
    from modules.voice import VoiceMixin

    class FakeVoice(VoiceMixin):
        def _voice_cfg(self, key, default=None):
            return cfg.get(key, default)

        async def _download_record(self, event, seg):
            return wav_path

    return FakeVoice()


def main():
    ok = True

    print("=== 准备测试音频 ===")
    if not os.path.isfile(SAMPLE_MP3):
        print("!! 样本不存在:", SAMPLE_MP3)
        return 2
    make_wav(SAMPLE_MP3, TEST_WAV)
    print(f"   wav: {TEST_WAV} {os.path.getsize(TEST_WAV)} bytes")

    print("\n=== 断言 1：asr_local.transcribe ===")
    from modules import asr_local

    asr_local.set_logger(print)
    t0 = time.time()
    text = asr_local.transcribe(TEST_WAV, "small", "zh", 5, 90)
    print(f"   结果: {text!r}  ({time.time() - t0:.2f}s)")
    if not text:
        print("   ✗ 没有转出文本")
        ok = False
    else:
        print("   ✓ 有文本")

    print("\n=== 断言 2：_transcribe，backend=local 且无任何 key ===")
    cfg = {"stt_backend": "local", "mimo_stt_api_key": "", "breeze_api_key": "",
           "local_stt_model": "small", "local_stt_max_seconds": 90, "mimo_stt_language": "zh"}
    fake = build_fake_voice(cfg, TEST_WAV)
    t1 = time.time()
    # _transcribe 现在返回 (文本, 元信息)，元信息里带 avg_logprob / no_speech_prob，
    # 上层靠它判断「这条识别值不值得信」。
    text2, meta2 = asyncio.run(fake._transcribe(TEST_WAV))
    print(f"   结果: {text2!r}  meta={meta2}  ({time.time() - t1:.2f}s)")
    if text2 != text:
        print("   ✗ 与直接调用不一致")
        ok = False
    else:
        print("   ✓ 一致")
    if not (meta2 and "avg_logprob" in meta2):
        print("   ✗ 元信息缺 avg_logprob（上层没法判可信度）")
        ok = False
    else:
        print("   ✓ 元信息含 avg_logprob")

    print("\n=== 断言 3：backend=mimo 但没 key → 必须干净地放弃，不能崩 ===")
    cfg3 = dict(cfg, stt_backend="mimo")
    fake3 = build_fake_voice(cfg3, TEST_WAV)
    text3, meta3 = asyncio.run(fake3._transcribe(TEST_WAV))
    print(f"   结果: {text3!r} meta={meta3!r}")
    if text3 is not None:
        print("   ✗ 本应为 None")
        ok = False
    else:
        print("   ✓ 返回 None（由上层跳过）")

    print("\n=== 断言 4：on_voice_message 把文本注入 event.message_str ===")
    from astrbot.api.message_components import Plain, Record

    chain = FakeChain()
    chain.append(Record(file=os.path.basename(SAMPLE_MP3)))
    ev = FakeEvent(chain)
    ev.message_str = "[语音]"
    fake4 = build_fake_voice(cfg, TEST_WAV)
    asyncio.run(fake4.on_voice_message(ev))
    print(f"   message_str: {ev.message_str!r}")
    if text2 and EXPECT_HINT in ev.message_str and text2[:6] in ev.message_str:
        print("   ✓ 文本已注入")
    else:
        print("   ✗ 注入失败")
        ok = False

    print("\n=== 断言 5：_stt_doubtful 的低置信度闸门 ===")
    cases = [
        ({"avg_logprob": -0.2, "no_speech_prob": 0.1, "duration": 6.0}, False),
        ({"avg_logprob": -1.6, "no_speech_prob": 0.1, "duration": 8.0}, True),
        ({"avg_logprob": -0.9, "no_speech_prob": 0.1, "duration": 1.2}, True),
        (None, False),
    ]
    bad = [c for c, want in cases if fake._stt_doubtful(c) is not want]
    print(f"   不符合预期的用例数: {len(bad)}")
    if bad:
        print("   ✗ 闸门判定不稳")
        ok = False
    else:
        print("   ✓ 低置信度会被拦下，正常结果放行")

    print("\n=== 清理 ===")
    try:
        os.unlink(TEST_WAV)
        print("   已删除", TEST_WAV)
    except Exception as exc:
        print("   删除失败:", exc)

    print("\n结论:", "全部通过" if ok else "有失败项")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
