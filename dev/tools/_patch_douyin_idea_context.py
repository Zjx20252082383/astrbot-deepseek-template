# -*- coding: utf-8 -*-
"""2026-11-21 「想发条抖音」加素材由头。

问题：这条主动行为 needs 为空，生成时脑子里没有任何素材，只能说一句空泛的
"忽然想发条抖音"，跟真实链路（要选题、画图、配音、文案）完全不搭，鑫鑫看到
就是"上下文不搭"。

改法：生成前把最近刷到的几条视频标题塞进 system，让她挑一条当由头。
不生成、不发布，仍然只说念头。
"""
import sys
from pathlib import Path

MAIN = Path(r"E:\Users\zjx\Desktop\deepseek接QQ小号\data\plugins\astrbot_plugin_shihai_behavior\main.py")

ANCHOR = '''                    "也不要提画图、配音、剪辑这些步骤，更不要问他「要我发吗」这种请示。")'''

NEW = '''                    "也不要提画图、配音、剪辑这些步骤，更不要问他「要我发吗」这种请示。")
                # 2026-11-21：她原来只能说一句空泛的"想发条抖音"，因为这条
                # 行为 needs 为空、手里没有任何素材，跟真实链路完全不搭。
                # 这里把最近刷到的标题递给她当由头，让念头落到具体东西上。
                try:
                    _wp = (Path(get_astrbot_plugin_data_path())
                           / "shihai" / "douyin_watch.json")
                    _wd = json.loads(_wp.read_text(encoding="utf-8"))
                    _picks = []
                    for _it in list(_wd.get("items") or [])[-3:]:
                        for _t in list(_it.get("titles") or [])[:2]:
                            _t = re.sub(r"\\s+", " ", str(_t)).strip()
                            if _t and _t not in _picks:
                                _picks.append(_t[:36])
                    if _picks:
                        system += ("\\n你最近刷到过这些（可以挑一条当由头，"
                                   "也可以完全不提）：\\n"
                                   + "\\n".join(f"- {_p}" for _p in _picks[:4]) + "\\n")
                except Exception:  # noqa: BLE001 - 账本没写/坏了就别加，不影响出话
                    pass'''


def run():
    b = MAIN.read_bytes()
    bom = b.startswith(b"\xef\xbb\xbf")
    text = b.decode("utf-8-sig").replace("\r\n", "\n")
    if "你最近刷到过这些" in text:
        print("[skip] 已加素材由头")
        return 0
    if text.count(ANCHOR) != 1:
        print(f"[FAIL] 锚点命中 {text.count(ANCHOR)}")
        return 1
    MAIN.write_bytes((b"\xef\xbb\xbf" if bom else b"") + text.replace(ANCHOR, NEW).encode("utf-8"))
    print("[ok] 已加素材由头")
    return 0


if __name__ == "__main__":
    sys.exit(run())
