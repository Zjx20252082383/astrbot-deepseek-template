# -*- coding: utf-8 -*-
"""诊断：直连火山 seed-tts-2.0，看返回的音频到底有没有声音。
"""
import base64
import json
import re
import sys
import urllib.request
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
cfg = json.loads((ROOT / "data/config/astrbot_plugin_clonetts_config.json").read_text(encoding="utf-8-sig"))
key = cfg.get("api_key") or ""
print("key present:", bool(key), "len:", len(key))

payload = {
    "user": {"uid": str(uuid.uuid4())},
    "req_params": {
        "text": "你好呀，我是小满。",
        "model": "seed-tts-2.0-expressive",
        "speaker": "zh_female_sajiaoxuemei_uranus_bigtts",
        "audio_params": {"format": "wav", "sample_rate": 24000},
        "additions": json.dumps({"explicit_language": "zh-cn", "disable_markdown_filter": True,
                                 "context_texts": ["轻快软糯的少女声线，自然口语。"]}, ensure_ascii=False),
    },
}
req = urllib.request.Request(
    "https://openspeech.bytedance.com/api/v3/tts/unidirectional",
    data=json.dumps(payload).encode(),
    headers={"X-Api-Key": key, "X-Api-Resource-Id": "seed-tts-2.0",
             "X-Api-Request-Id": str(uuid.uuid4()), "Content-Type": "application/json"},
)
try:
    body = urllib.request.urlopen(req, timeout=60).read()
except Exception as exc:
    print("HTTP FAIL:", type(exc).__name__, exc)
    sys.exit(1)

print("body bytes:", len(body))
txt = body.decode("utf-8", "replace")
print("head 300:", txt[:300])
chunks = re.findall(r'"data":"([^"]+)"', txt)
print("data chunks:", len(chunks))
audio = b"".join(base64.b64decode(c) for c in chunks)
print("audio bytes:", len(audio))
print("head hex:", audio[:48].hex())
nz = len(audio) - audio.count(0)
print("non-zero bytes:", nz, "ratio: %.3f" % (nz / max(1, len(audio))))
out = ROOT / "data/temp/diag_volc.wav"
out.parent.mkdir(parents=True, exist_ok=True)
out.write_bytes(audio)
print("saved:", out)
