"""量一段人声的基频（f0）分布，用来判断要不要转调。

背景：RVC 会把输入的音高硬拉到模型自己的音域，源歌跟音色差得多就会"怪"。
这个脚本只回答一件事：这段人声的中位 f0 是多少赫兹、折算成半音跟谁差多少。

用法：runtime\\python.exe scripts\\rvc_f0_probe.py <wav 或 mp3>
"""
import statistics
import sys

import librosa
import numpy as np

def main() -> int:
    if len(sys.argv) < 2:
        print("用法: rvc_f0_probe.py <音频文件>")
        return 2
    path = sys.argv[1]
    y, sr = librosa.load(path, sr=16000, mono=True)
    f0, voiced, _ = librosa.pyin(y, fmin=50, fmax=1100, sr=sr,
                                 frame_length=1024, hop_length=160)
    vals = f0[voiced & np.isfinite(f0)]
    if vals.size == 0:
        print("这段没有稳定的基频（可能是伴奏/静音）")
        return 1
    med = float(np.median(vals))
    p10, p90 = np.percentile(vals, [10, 90])
    def st(hz: float) -> float:
        return 12.0 * np.log2(hz / 440.0)
    print(f"时长 {len(y)/sr:.1f}s  有效帧 {vals.size}")
    print(f"中位 f0 = {med:.1f} Hz = {st(med):+.1f} 半音(相对440Hz)")
    print(f"P10 = {p10:.1f} Hz  P90 = {p90:.1f} Hz")
    print(f"音域跨度 {(st(p90)-st(p10)):.1f} 半音")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
