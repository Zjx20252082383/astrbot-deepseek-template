"""量一张手机整屏截图走到云端视觉时到底算多少 token、多少钱。

用法：python scripts/measure_vision_tokens.py <图片URL或本地路径>
单价按百炼 flash：未命中输入 2 元/百万、命中 0.04、输出 8。
"""

import base64
import json
import os
import sys
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "src", "front_end"))

import serve  # noqa: E402

R_MISS, R_HIT, R_OUT = 2.0, 0.04, 8.0


def load(src: str) -> tuple[bytes, str]:
    if src.startswith("http"):
        with urllib.request.urlopen(src, timeout=60) as r:
            blob = r.read()
        ctype = r.headers.get("Content-Type", "image/jpeg")
        return blob, ctype.split("/")[-1].split(";")[0]
    with open(src, "rb") as f:
        blob = f.read()
    ext = os.path.splitext(src)[1].lstrip(".").lower()
    return blob, ext or "jpeg"


def main() -> int:
    src = sys.argv[1] if len(sys.argv) > 1 else ""
    if not src:
        print("给一张图：URL 或本地路径")
        return 1
    blob, kind = load(src)
    print(f"图 {len(blob) / 1024:.0f} KB，格式 {kind}")

    base, key, model = serve._llm_config()
    data_uri = f"data:image/{kind};base64," + base64.b64encode(blob).decode("ascii")
    body = {
        "model": model,
        "temperature": 0.2,
        "max_tokens": 120,
        "messages": [{"role": "user", "content": [
            {"type": "text", "text": serve._LIVE_PROMPT},
            {"type": "image_url", "image_url": {"url": data_uri}},
        ]}],
    }
    req = urllib.request.Request(
        base + "/chat/completions",
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": "Bearer " + key},
        method="POST")
    with urllib.request.urlopen(req, timeout=120) as resp:
        payload = json.loads(resp.read().decode("utf-8", "replace"))

    usage = payload.get("usage") or {}
    detail = usage.get("prompt_tokens_details") or {}
    inp = int(usage.get("prompt_tokens") or 0)
    hit = int(detail.get("cached_tokens") or 0)
    miss = max(0, inp - hit)
    out = int(usage.get("completion_tokens") or 0)
    cost = (miss * R_MISS + hit * R_HIT + out * R_OUT) / 1_000_000

    text = ((payload.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
    print(f"模型 {payload.get('model') or model}")
    print(f"输入 {inp} token（命中 {hit} / 未命中 {miss}）+ 输出 {out}")
    print(f"这一帧 ≈ {cost:.5f} 元")
    print(f"一分钟（7 秒一帧，约 8.6 帧）≈ {cost * 8.6:.4f} 元")
    print(f"一小时 ≈ {cost * 8.6 * 60:.2f} 元")
    print("它看到了：" + str(text).strip()[:200])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
