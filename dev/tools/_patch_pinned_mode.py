"""加 pinned 模式：固定 15 个工具，其余走 call_tool 总机（B 方案）。"""

import io
import py_compile
import shutil
import time

TB = (r"E:\Users\zjx\Desktop\deepseek接QQ小号\data\plugins"
      r"\astrbot_plugin_shihai_behavior\modules\toolbox.py")
CFG = (r"E:\Users\zjx\Desktop\deepseek接QQ小号\data\config"
       r"\astrbot_plugin_shihai_behavior_config.json")
TS = time.strftime("%Y%m%d_%H%M")

OLD_MODE = 'in ("shadow", "active", "off"):'
NEW_MODE = 'in ("shadow", "active", "off", "pinned"):'

OLD_ANCHOR = "            # 静态裁剪（shadow / off 路径）"
NEW_BLOCK = '''            # pinned（2026-11-21 B 方案）：只下发这一把固定工具，字节级不变，
            # 工具块从此进缓存；其余工具靠 call_tool 总机按名字调。
            # 检索意图成立时才把 web_search 临时加进来（那轮本来就要付新消息的钱）。
            if mode == "pinned":
                keep = set(self.PINNED_TOOLS)
                if self._search_intent(query):
                    keep |= set(self.SEARCH_ON_DEMAND)
                drop = [t for t in tools if getattr(t, "name", "") not in keep]
                saved = sum(self._tool_schema_chars(t) for t in drop)
                for t in drop:
                    try:
                        ts.remove_tool(t.name)
                    except Exception:  # noqa: BLE001
                        pass
                left = len(getattr(ts, "tools", []))
                pct = (100.0 * saved / chars) if chars else 0.0
                logger.info("[pinned] 固定集 %d→%d，schema %d→%d 字符（省 %d，%.1f%%）"
                            "cn=%d 保留=%s",
                            len(tools), left, chars, chars - saved,
                            saved, pct,
                            sum(self._tool_schema_cn(t) for t in tools
                                if getattr(t, "name", "") in keep),
                            ",".join(sorted(keep)))
                try:
                    _sid_p = str(getattr(req, "session_id", "") or "")
                    _book_p = getattr(self, "_last_pinned_chars", None)
                    if _book_p is None:
                        _book_p = {}
                        self._last_pinned_chars = _book_p
                    _now_p = chars - saved
                    _prev_p = _book_p.get(_sid_p)
                    if _prev_p is not None and _prev_p != _now_p:
                        logger.warning("[pinned] 工具块变了：%d→%d 字符（前言会失效）",
                                       _prev_p, _now_p)
                    _book_p[_sid_p] = _now_p
                except Exception:  # noqa: BLE001
                    pass
                return

            # 静态裁剪（shadow / off 路径）'''

PINNED = '''    # B 方案固定集（2026-11-21 鑫鑫定）：高频零跳，低频全走 call_tool。
    # 判据：抖音/唱歌/语音/贴纸是她表达性格的路，不该付多跳税；
    # 冷工具（梗图、贴纸库、调参、账本维护）多一跳无所谓。
    PINNED_TOOLS = frozenset((
        "send_group_msg", "list_my_groups", "send_message_to_user",
        "create_future_task", "recall_transcript", "memory_remember",
        "read_diary", "write_diary",
        "post_douyin", "reply_douyin_comment", "read_douyin_comments",
        "check_likes", "cover_song_by_name", "send_voice", "add_sticker",
        "call_tool",
    ))

'''


def main():
    src = io.open(TB, encoding="utf-8").read()
    assert src.count(OLD_MODE) == 1, "mode 值锚点异常"
    assert src.count(OLD_ANCHOR) == 1, "静态裁剪锚点异常"
    assert "PINNED_TOOLS" not in src, "已经加过了"
    src = src.replace(OLD_MODE, NEW_MODE)
    src = src.replace("    # 按需工具（2026-11-21 鑫鑫定）", PINNED + "    # 按需工具（2026-11-21 鑫鑫定）")
    src = src.replace(OLD_ANCHOR, NEW_BLOCK)
    shutil.copy2(TB, TB[:-3] + ".bak_pinned_%s" % TS)
    io.open(TB, "w", encoding="utf-8", newline="\n").write(src)
    py_compile.compile(TB, doraise=True)
    print("OK toolbox.py 加 pinned 模式，编译通过")

    import json
    cfg = json.load(open(CFG, encoding="utf-8-sig"))
    tb = cfg.setdefault("toolbox", {})
    old = tb.get("toolrag_mode")
    tb["toolrag_mode"] = "pinned"
    shutil.copy2(CFG, CFG + ".bak_pinned_%s" % TS)
    io.open(CFG, "w", encoding="utf-8", newline="\n").write(
        json.dumps(cfg, ensure_ascii=False, indent=2))
    print("OK 配置 toolrag_mode：%r → 'pinned'" % old)


main()
