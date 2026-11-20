# -*- coding: utf-8 -*-
"""把 voice_archive 里攒下的语音合并成一条，顺带报够不够 RVC 训练。

用法：
    python tools/voice_archive_merge.py                # 合并 + 报告
    python tools/voice_archive_merge.py --dry-run      # 只统计不合并

背景（2026-11-16）：
    dafeiyu_core.py 的 _cleanup_later 原来是发完 60 秒 os.remove，等于每发一条
    语音就销毁一条，voice_cache 里只剩删失败的幸存者。已改成归档到
    voice_archive/<日期>/。这个脚本就是定期来收割的。

RVC 训练一般要 10~30 分钟干净人声，脚本按这个门槛给结论。
"""
import sys
import json
import shutil
import subprocess
import argparse
from pathlib import Path
from datetime import datetime

ROOT = Path(__file__).resolve().parents[1]
ARCHIVE = ROOT / "data" / "plugins" / "astrbot_plugin_shihai_behavior" / "voice_archive"
OUT_DIR = ROOT / "data" / "voice_dataset"
FFMPEG = Path(sys.executable).parent / "ffmpeg_bin" / "ffmpeg.EXE"
FFPROBE = Path(sys.executable).parent / "ffmpeg_bin" / "ffprobe.EXE"

# 训练目标区间（分钟）
TARGET_MIN, TARGET_MAX = 10, 30


def probe(path: Path) -> float:
    """返回秒数，失败给 0"""
    try:
        out = subprocess.run(
            [str(FFPROBE), "-v", "error", "-show_entries", "format=duration",
             "-of", "json", str(path)],
            capture_output=True, text=True, encoding="utf-8", timeout=30)
        return float(json.loads(out.stdout or "{}").get("format", {}).get("duration", 0))
    except Exception:
        return 0.0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--archive", default=None,
                    help="指定归档目录（默认 voice_archive，测试时用）")
    a = ap.parse_args()

    arch = Path(a.archive) if a.archive else ARCHIVE
    if not arch.exists():
        print(f"[voice] 归档目录还不存在：{arch}")
        print("        说明归档还没开始跑（需要重启后发过语音才会有）。")
        return 1

    files = sorted(
        [p for p in arch.rglob("*")
         if p.is_file() and p.suffix.lower() in (".mp3", ".wav")],
        key=lambda p: p.stat().st_mtime)

    if not files:
        print(f"[voice] 归档目录是空的：{arch}")
        return 1

    durs = [(p, probe(p)) for p in files]
    total = sum(d for _, d in durs)

    print(f"[voice] 归档 {len(files)} 条，合计 {total:.1f}s = {total/60:.2f} 分钟")
    print(f"[voice] 时间跨度：{datetime.fromtimestamp(durs[0][0].stat().st_mtime):%Y-%m-%d %H:%M}"
          f" ~ {datetime.fromtimestamp(durs[-1][0].stat().st_mtime):%Y-%m-%d %H:%M}")

    # 按天统计
    from collections import Counter
    days = Counter(datetime.fromtimestamp(p.stat().st_mtime).strftime("%Y-%m-%d")
                   for p, _ in durs)
    print(f"[voice] 覆盖 {len(days)} 天：")
    for day, n in sorted(days.items()):
        sub_total = sum(d for p, d in durs
                        if datetime.fromtimestamp(p.stat().st_mtime).strftime("%Y-%m-%d") == day)
        print(f"         {day}  {n} 条  {sub_total:.1f}s")

    mins = total / 60
    if mins < TARGET_MIN:
        gap = TARGET_MIN - mins
        if len(days) < 3:
            print(f"\n[voice] 结论：{mins:.1f} 分钟，距 RVC 下限 {TARGET_MIN} 分钟还差 {gap:.1f} 分钟"
                  f"（只覆盖 {len(days)} 天，速度估算不准，仅供参考）")
        else:
            per_day = mins / len(days)
            print(f"\n[voice] 结论：{mins:.1f} 分钟，距 RVC 下限 {TARGET_MIN} 分钟还差 {gap:.1f} 分钟"
                  f"（按 {per_day:.2f} 分钟/天，还需约 {gap/per_day:.0f} 天）")
    elif mins < TARGET_MAX:
        print(f"\n[voice] 结论：{mins:.1f} 分钟，够跑 RVC 下限训练")
    else:
        print(f"\n[voice] 结论：{mins:.1f} 分钟，足够 RVC 训练")

    if a.dry_run:
        return 0

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d")
    out_mp3 = OUT_DIR / f"merged_{stamp}.mp3"

    # concat 清单
    lst = OUT_DIR / f".concat_{stamp}.txt"
    with open(lst, "w", encoding="utf-8") as f:
        for p, _ in durs:
            f.write(f"file '{p.as_posix()}'\n")

    ok = False
    try:
        # 先试无损拼接（同一 TTS 参数，通常成功）
        r = subprocess.run(
            [str(FFMPEG), "-y", "-f", "concat", "-safe", "0", "-i", str(lst),
             "-c", "copy", str(out_mp3)],
            capture_output=True, text=True, encoding="utf-8", timeout=300)
        ok = r.returncode == 0 and out_mp3.exists() and out_mp3.stat().st_size > 1024
        if not ok:
            # 退回重编码（参数不一致时）
            r2 = subprocess.run(
                [str(FFMPEG), "-y", "-f", "concat", "-safe", "0", "-i", str(lst),
                 "-ar", "24000", "-ac", "1", "-b:a", "96k", str(out_mp3)],
                capture_output=True, text=True, encoding="utf-8", timeout=600)
            ok = r2.returncode == 0 and out_mp3.exists() and out_mp3.stat().st_size > 1024
            if not ok:
                print("[voice] 合并失败：", (r2.stderr or "")[-300:])
    except Exception as e:
        print(f"[voice] 合并异常: {type(e).__name__}: {e}")

    try:
        lst.unlink(missing_ok=True)
    except Exception:
        pass

    if ok:
        merged_dur = probe(out_mp3)
        print(f"\n[voice] 已合并 -> {out_mp3}")
        print(f"[voice] 合并后 {merged_dur:.1f}s = {merged_dur/60:.2f} 分钟，"
              f"{out_mp3.stat().st_size:,} B")
        # 原始文件也打包一份，训练时可能要用单条
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
