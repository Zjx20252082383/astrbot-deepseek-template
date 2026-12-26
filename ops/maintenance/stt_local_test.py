# -*- coding: utf-8 -*-
"""本地语音识别测试（离线、不花钱、不碰线上进程）。

用法：
    python scripts/stt_local_test.py <音频1> [音频2 ...] [--model small] [--backend fw|funasr]

目的：在没有 MiMo/Breeze key 的情况下，验证「本机能否把一段中文语音转成文字」，
以及转写耗时，为 eval 语音理解链路是否可切到本地 ASR 提供依据。

注意：只读音频 + 本机推理，不改任何配置、不重启 AstrBot。
"""
import argparse
import os
import sys
import time
import traceback


def _fmt(t):
    return f"{t:.2f}s"


def run_faster_whisper(paths, model_size="small", device="cpu", compute_type="int8"):
    from faster_whisper import WhisperModel

    t0 = time.time()
    model = WhisperModel(model_size, device=device, compute_type=compute_type)
    load = time.time() - t0
    print(f"[fw] 模型 {model_size} 加载 {_fmt(load)}（device={device}, compute={compute_type}）")

    results = []
    for p in paths:
        t1 = time.time()
        segs, info = model.transcribe(p, language="zh", vad_filter=True, beam_size=5)
        text = "".join(s.text for s in segs).strip()
        cost = time.time() - t1
        dur = getattr(info, "duration", 0) or 0
        print(f"[fw] {os.path.basename(p)}  时长 {dur:.1f}s  耗时 {_fmt(cost)}  RTF={cost / dur if dur else 0:.2f}")
        print(f"      -> {text}")
        results.append((p, text, cost, dur))
    return results


def run_funasr(paths, model_name="paraformer-zh"):
    from funasr import AutoModel

    t0 = time.time()
    model = AutoModel(model=model_name, disable_update=True, device="cpu")
    load = time.time() - t0
    print(f"[funasr] 模型 {model_name} 加载 {_fmt(load)}")

    results = []
    for p in paths:
        t1 = time.time()
        out = model.generate(input=p, batch_size_s=300)[0]
        text = (out.get("text") or "").strip()
        cost = time.time() - t1
        print(f"[funasr] {os.path.basename(p)}  耗时 {_fmt(cost)}")
        print(f"         -> {text}")
        results.append((p, text, cost, 0))
    return results


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("paths", nargs="+")
    ap.add_argument("--model", default="small")
    ap.add_argument("--backend", default="fw", choices=["fw", "funasr"])
    ap.add_argument("--device", default="cpu")
    ap.add_argument("--compute", default="int8")
    a = ap.parse_args()

    for p in a.paths:
        if not os.path.isfile(p):
            print(f"!! 文件不存在: {p}")
            return 2

    try:
        if a.backend == "fw":
            run_faster_whisper(a.paths, a.model, a.device, a.compute)
        else:
            run_funasr(a.paths)
    except Exception:
        traceback.print_exc()
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
