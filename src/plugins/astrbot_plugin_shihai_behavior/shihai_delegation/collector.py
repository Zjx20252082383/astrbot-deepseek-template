"""收集与验收：只认产物，不承认“它说已完成”。
"""
from __future__ import annotations

import re
import time
from pathlib import Path

from .workorder import task_dir

IGNORE_NAMES = {"workorder.json", "prompt.md", "READY", "status.json"}
SENSITIVE = [
    re.compile(r"sk-[A-Za-z0-9]{16,}"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"\b1[3-9]\d{9}\b"),
    re.compile(r"\b\d{17}[\dXx]\b"),
]

EXT_BY_DELIVER = {
    "text": (".md", ".txt"),
    "file": (".md", ".txt", ".html", ".json", ".csv"),
    "image": (".png", ".jpg", ".jpeg", ".webp"),
    "audio": (".wav", ".mp3", ".m4a", ".ogg"),
}


def _candidates(task_id: str, deliver: str) -> list[Path]:
    d = task_dir(task_id)
    exts = EXT_BY_DELIVER.get(deliver, ())
    out = []
    for p in d.iterdir():
        if not p.is_file() or p.name in IGNORE_NAMES or p.name.startswith("."):
            continue
        if p.suffix.lower() in exts:
            out.append(p)
    return sorted(out, key=lambda x: x.stat().st_mtime, reverse=True)


def _scan_sensitive(text: str) -> str | None:
    for rx in SENSITIVE:
        m = rx.search(text)
        if m:
            return m.group(0)
    return None


def validate(path: Path, deliver: str, min_bytes: int = 200) -> dict:
    """返回 {ok, reason, meta}。reason 直接进账本，不修饰。
"""
    if not path.exists():
        return {"ok": False, "reason": "文件不存在", "meta": {}}
    size = path.stat().st_size
    meta = {"bytes": size, "name": path.name}

    if deliver in ("text", "file"):
        if size < min_bytes:
            return {"ok": False, "reason": f"过短（{size} 字节，需 >{min_bytes}）", "meta": meta}
        text = path.read_text(encoding="utf-8", errors="ignore")
        hit = _scan_sensitive(text)
        if hit:
            return {"ok": False, "reason": f"含敏感串：{hit[:6]}…", "meta": meta}
        return {"ok": True, "reason": "", "meta": {**meta, "chars": len(text)}}

    if deliver == "image":
        try:
            from PIL import Image, ImageStat
        except ImportError:
            return {"ok": False, "reason": "缺少 Pillow，无法校验图像", "meta": meta}
        try:
            img = Image.open(path)
            img.load()
        except Exception as e:
            return {"ok": False, "reason": f"图像无法解码：{e}", "meta": meta}
        w, h = img.size
        gray = img.convert("L")
        std = ImageStat.Stat(gray).stddev[0] if gray.size else 0
        meta.update({"w": w, "h": h, "stddev": round(std, 1), "format": img.format})
        if min(w, h) < 256:
            return {"ok": False, "reason": f"尺寸过小 {w}x{h}", "meta": meta}
        if std < 8:
            return {"ok": False, "reason": f"几乎是纯色（stddev={std:.1f}）", "meta": meta}
        return {"ok": True, "reason": "", "meta": meta}

    if deliver == "audio":
        if size < 10_000:
            return {"ok": False, "reason": f"音频过短（{size} 字节）", "meta": meta}
        return {"ok": True, "reason": "", "meta": meta}

    return {"ok": False, "reason": f"未知 deliver：{deliver}", "meta": meta}


def collect(task_id: str, deliver: str, timeout: int = 900, interval: int = 5,
            min_bytes: int = 200) -> dict:
    """阻塞等待产物。超时返回 ok=False，由上层如实上报，不假装办成了。
"""
    deadline = time.time() + max(1, timeout)
    while time.time() < deadline:
        cands = _candidates(task_id, deliver)
        if cands:
            v = validate(cands[0], deliver, min_bytes)
            if v["ok"]:
                return {"ok": True, "path": str(cands[0]), **v}
            # 文件出现了但没通过：再等一轮，可能是写了一半
        time.sleep(interval)
    cands = _candidates(task_id, deliver)
    if cands:
        v = validate(cands[0], deliver, min_bytes)
        return {"ok": False, "path": str(cands[0]), "reason": v["reason"] or "验收未通过", "meta": v["meta"]}
    return {"ok": False, "path": None, "reason": f"{timeout}s 内无产物", "meta": {}}
