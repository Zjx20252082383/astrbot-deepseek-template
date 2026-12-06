# -*- coding: utf-8 -*-
"""2026-11-21 新增 /她看了啥：把刷抖音/搜视频的记录摊给鑫鑫看。

原来记录只落在 data/plugin_data/shihai/douyin_watch.json，手机上没入口，
鑫鑫问"她刷了啥我要在哪看"——加一条零模型成本的本地命令。
"""
import sys
from pathlib import Path

PLUG = Path(r"E:\Users\zjx\Desktop\deepseek接QQ小号\data\plugins\astrbot_plugin_shihai_behavior")
MAIN = PLUG / "main.py"

ANCHOR = '''        yield event.plain_result(f"第{week}周。\\n{block}")'''

NEW = '''        yield event.plain_result(f"第{week}周。\\n{block}")

    @filter.command("她看了啥", alias={"刷了什么", "搜了什么"})
    async def cmd_douyin_watch_log(self, event: AstrMessageEvent):
        """手动查小满最近刷/搜了什么抖音。用法：/她看了啥

        2026-11-21：记录一直在，只是没有入口——鑫鑫问"她刷了/搜索了
        什么视频我要在哪看得到"。这里只读本地账本，不调模型，零成本。
        """
        sid = str(getattr(event, "get_sender_id", lambda: "")() or "")
        if str(self.owner_qid) and sid != str(self.owner_qid):
            yield event.plain_result("这个只给鑫鑫看。")
            return
        p = Path(get_astrbot_plugin_data_path()) / "shihai" / "douyin_watch.json"
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except Exception as e:  # noqa: BLE001 - 文件没写/坏了都给一句人话
            yield event.plain_result(f"还没有刷的记录，或者读不出来：{type(e).__name__}")
            return
        items = list(data.get("items") or [])
        if not items:
            yield event.plain_result("账本里还空着，她还没刷过。")
            return
        lines = [f"最近 {min(3, len(items))} 轮（账本共 {len(items)} 轮）："]
        for it in items[-3:]:
            kind = {"feed": "刷推荐", "search": "搜视频"}.get(
                str(it.get("kind") or ""), str(it.get("kind") or "?"))
            ts = float(it.get("at") or 0)
            when = time.strftime("%m-%d %H:%M", time.localtime(ts)) if ts else "时间不明"
            kw = str(it.get("keyword") or "").strip()
            lines.append(f"· {when} {kind}" + (f"，搜的是「{kw}」" if kw else ""))
            titles = [str(t).strip() for t in (it.get("titles") or []) if str(t).strip()]
            if not titles:
                lines.append("   （这一轮没记下标题）")
            for i, t in enumerate(titles[:5], 1):
                lines.append(f"   {i}. {re.sub(r'\\s+', ' ', t)[:40]}")
        yield event.plain_result("\\n".join(lines))'''


def main():
    b = MAIN.read_bytes()
    bom = b.startswith(b"\xef\xbb\xbf")
    text = b.decode("utf-8-sig").replace("\r\n", "\n")
    if "cmd_douyin_watch_log" in text:
        print("  [skip] 命令已存在")
        return 0
    if text.count(ANCHOR) != 1:
        print(f"  [FAIL] 锚点命中 {text.count(ANCHOR)}")
        return 1
    text = text.replace(ANCHOR, NEW)
    MAIN.write_bytes((b"\xef\xbb\xbf" if bom else b"") + text.encode("utf-8"))
    print("  [ok] 已加 /她看了啥")
    return 0


if __name__ == "__main__":
    sys.exit(main())
