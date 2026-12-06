# -*- coding: utf-8 -*-
"""NO_CONFIRM_V4：清掉剩下三处残留——watch 模块的 confirm 参数、schema、配置文件。"""
import json
import shutil
import sys
from datetime import datetime
from pathlib import Path

BASE = Path(r"E:\Users\zjx\Desktop\deepseek接QQ小号")
PLUG = BASE / "data" / "plugins" / "astrbot_plugin_shihai_behavior"
WATCH = PLUG / "modules" / "douyin_watch.py"
SCHEMA = PLUG / "_conf_schema.json"
CONFIG = BASE / "data" / "config" / "astrbot_plugin_shihai_behavior_config.json"

stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
fails = []


# ---------- 1. watch ----------
t = WATCH.read_text(encoding="utf-8")
old = ('    async def _send_ask(self, video_id: str, target: str, text: str,\n'
       '                        confirm: bool = False) -> bool:\n'
       '        args = ["ask", "--video-id", video_id, "--target", target, "--text", text]\n'
       '        if confirm:\n'
       '            args.append("--confirm")')
new = ('    async def _send_ask(self, video_id: str, target: str, text: str) -> bool:\n'
       '        # NO_CONFIRM_V4：@ 一次到底，不再分两步\n'
       '        args = ["ask", "--video-id", video_id, "--target", target,\n'
       '                "--text", text, "--confirm"]')
if t.count(old) != 1:
    fails.append(f"watch._send_ask 命中 {t.count(old)}")
else:
    t = t.replace(old, new)

call_old = 'await self._send_ask(vid, "qiuqiu", text, confirm=False)'
call_new = 'await self._send_ask(vid, "qiuqiu", text)'
if t.count(call_old) != 1:
    fails.append(f"watch 调用命中 {t.count(call_old)}")
else:
    t = t.replace(call_old, call_new)

if "confirm" in t.replace("--confirm", ""):
    fails.append("watch 仍有 confirm 字样")

if not fails:
    shutil.copy2(WATCH, WATCH.with_name(f"douyin_watch.py_bak_noconfirm4_{stamp}"))
    WATCH.write_text(t, encoding="utf-8")


# ---------- 2. schema ----------
raw = SCHEMA.read_bytes()
obj = json.loads(raw.decode("utf-8"))
dp = obj.get("douyin_post")
if isinstance(dp, dict):
    items = dp.get("items") or {}
    if list(items.keys()) == ["confirm_before_publish"]:
        obj.pop("douyin_post")
    else:
        fails.append(f"schema 里 douyin_post 还有其他项：{list(items.keys())}")
else:
    print("[skip] schema 已无 douyin_post")

if not fails:
    SCHEMA.write_bytes(json.dumps(obj, ensure_ascii=False, indent=2).encode("utf-8"))


# ---------- 3. 配置 ----------
cfg_raw = CONFIG.read_bytes()
cfg = json.loads(cfg_raw.decode("utf-8-sig"))
if "douyin_post" in cfg:
    cfg.pop("douyin_post")
    CONFIG.write_bytes(json.dumps(cfg, ensure_ascii=False, indent=2).encode("utf-8-sig"))
else:
    print("[skip] 配置里已无 douyin_post")


if fails:
    print("[fail]")
    for f in fails:
        print("  -", f)
    sys.exit(1)
print("[ok] watch / schema / 配置三处已清干净")
