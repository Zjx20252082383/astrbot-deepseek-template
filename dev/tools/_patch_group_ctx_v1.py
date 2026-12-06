# -*- coding: utf-8 -*-
"""GROUP_CTX_V1：给 _owner_group_ids 加逐字归档兜底 + 填 known_people。

背景：会话分片键重启就清零，私聊补群上下文的日志停在 11-13，之后零条。
_group_ids_for 早就有归档主路了，_owner_group_ids 一直只查分片。
"""
import json
import shutil
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(r"E:\Users\zjx\Desktop\deepseek接QQ小号")
MAIN = ROOT / "data" / "plugins" / "astrbot_plugin_shihai_behavior" / "main.py"
CFG = ROOT / "data" / "config" / "astrbot_plugin_shihai_behavior_config.json"
MARK = "GROUP_CTX_V1"

OLD = '''        out: list = []
        try:
            items = getattr(self._sess, "items", None) or {}
        except Exception:  # noqa: BLE001
            return out
        owner = str(getattr(self, "owner_qid", "") or "")
'''

NEW = '''        out: list = []
        owner = str(getattr(self, "owner_qid", "") or "")
        # GROUP_CTX_V1（2026-11-21）：主路改成逐字归档。会话分片键只在“真进过
        # LLM”时才建、重启就清零（私聊补群上下文当天零条就是这么来的），
        # 只查分片等于重启后失忆；归档在磁盘上，重启也还在。
        if owner:
            try:
                for gid in (self._transcript.group_ids_of_sender(owner) or []):
                    gid = str(gid or "").strip()
                    if gid and gid not in out:
                        out.append(gid)
            except Exception as e:  # noqa: BLE001
                logger.warning("[group-ctx] 按主人号查群失败: %s %s",
                               type(e).__name__, e)
        try:
            items = getattr(self._sess, "items", None) or {}
        except Exception:  # noqa: BLE001
            items = {}
'''

fails = []

text = MAIN.read_text(encoding="utf-8")
if MARK in text:
    print("[skip] main.py 已有 GROUP_CTX_V1")
else:
    n = text.count(OLD)
    if n != 1:
        fails.append(f"main.py 片段命中 {n} 次")
    else:
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        shutil.copy2(MAIN, MAIN.with_name(f"main.py_bak_groupctx_{stamp}"))
        MAIN.write_text(text.replace(OLD, NEW), encoding="utf-8")
        print("[ok] main.py 已加归档兜底")

# known_people
try:
    raw = CFG.read_text(encoding="utf-8-sig")
    cfg = json.loads(raw)
    before = cfg.get("known_people")
    if before == {"3165651266": ["燏", "鑫鑫的姐姐"]}:
        print("[skip] known_people 已是目标值")
    else:
        shutil.copy2(CFG, CFG.with_name(
            f"astrbot_plugin_shihai_behavior_config.json_bak_known_{datetime.now().strftime('%Y%m%d_%H%M%S')}"))
        cfg["known_people"] = {"3165651266": ["燏", "鑫鑫的姐姐"]}
        CFG.write_text(json.dumps(cfg, ensure_ascii=False, indent=2),
                       encoding="utf-8-sig")
        print(f"[ok] known_people: {before!r} -> {cfg['known_people']!r}")
except Exception as e:  # noqa: BLE001
    fails.append(f"配置读写失败: {type(e).__name__}: {e}")

if fails:
    print("[fail]")
    for f in fails:
        print("  -", f)
    sys.exit(1)
print("[done]")
