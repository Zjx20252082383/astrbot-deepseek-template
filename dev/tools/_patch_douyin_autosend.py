# -*- coding: utf-8 -*-
"""2026-11-21 抖音直发改造（发布 / 回评论）+ 配置开关。

原因：鑫鑫说"她直接发就行，每次都要我发一个'发'，还一直请求失败"。
发布侧原来跑两趟（预演上传一次 → 等口令 → publish_hold 再上传一次），
既慢又容易在第二趟失败；回评论侧同理（填好 → 等口令 → 再跑一次）。

锚点一律用单行，命中多次就拒绝改，避免误伤。
"""
import json
import sys
from pathlib import Path

PLUG = Path(r"E:\Users\zjx\Desktop\deepseek接QQ小号\data\plugins\astrbot_plugin_shihai_behavior")
DRAW = PLUG / "draw.py"
SCHEMA = PLUG / "_conf_schema.json"


def read(p: Path):
    b = p.read_bytes()
    # 统一成 LF：draw.py 是 CRLF，跨行锚点用 \n 会一条都对不上（本轮踩过）
    return b.decode("utf-8-sig").replace("\r\n", "\n"), b.startswith(b"\xef\xbb\xbf")


def write(p: Path, text: str, bom: bool):
    p.write_bytes((b"\xef\xbb\xbf" if bom else b"") + text.encode("utf-8"))


AUTO_METHOD = '''    def _douyin_auto_send(self) -> bool:
        """抖音发布 / 回评论是否一次到底（2026-11-21）。

        鑫鑫原话："我觉得可以她直接发就行吗？每次都要我发一个「发」，
        还一直请求失败"。默认 True：准备完直接发，不再停在按钮前等口令。
        schema 里的 douyin_post.confirm_before_publish 设成 True 可退回旧两步。
        """
        cfg = self.config.get("douyin_post")
        if not isinstance(cfg, dict):
            return True
        return not bool(cfg.get("confirm_before_publish", False))

    def _read_publish_status(self, media_dir: Path) -> dict:'''

AUTO_PUBLISH = '''        # 2026-11-21 直发：不再跑"预演上传 → 等口令 → 再上传一遍"两趟。
        # 预演那趟的上传是白做的（publish_hold 会自己再传），第二趟最容易卡在
        # 抢锁/转码上，鑫鑫看到的就是"一直请求失败"。这里直接落待发记录，交给
        # publish_hold 一次上传。若抖音弹短信验证码，那一步照旧回来问。
        if self._douyin_auto_send() and not confirm:
            try:
                pending_file.write_text(json.dumps({
                    "video": str(vid_path),
                    "title": title_to_post,
                    "caption": caption,
                    "ts": now,
                }, ensure_ascii=False), encoding="utf-8")
            except Exception as e:  # noqa: BLE001 - 写不进就退回两步流程
                logger.warning("[post_douyin] 直发暂存失败，退回两步: %s", e)
            else:
                logger.info("[post_douyin] 直发模式，直接起发布进程（只上传一次）")
                return await self._confirm_pending_post(
                    pending_file, state_file, proj)

        # 不带 --confirm：网页脚本只上传、填好内容，停在发布按钮前等确认'''

AUTO_REPLY = '''        auto_send = self._douyin_auto_send()   # 2026-11-21：默认一次发出去
        cmd = [sys.executable, str(web_script), "reply",
               "--match", match, "--text", reply_text]
        if auto_send:
            cmd.append("--confirm")'''

CHECK_AUTO = '''AUTO_IS_DEFINED = True   # 占位，便于 grep 确认已打补丁'''


def patch_text():
    text, bom = read(DRAW)
    steps = []

    # P1：插入 _douyin_auto_send
    if "_douyin_auto_send" in text:
        print("  [skip] P1 已有 _douyin_auto_send")
    else:
        anchor = "    def _read_publish_status(self, media_dir: Path) -> dict:"
        if text.count(anchor) != 1:
            print(f"  [FAIL] P1 锚点命中 {text.count(anchor)}")
            return False
        text = text.replace(anchor, AUTO_METHOD)
        print("  [ok] P1 插入 _douyin_auto_send")

    # P2：发布直发
    if '直发模式，直接起发布进程' in text:
        print("  [skip] P2 已是直发")
    else:
        anchor = "        # 不带 --confirm：网页脚本只上传、填好内容，停在发布按钮前等确认"
        if text.count(anchor) != 1:
            print(f"  [FAIL] P2 锚点命中 {text.count(anchor)}")
            return False
        text = text.replace(anchor, AUTO_PUBLISH)
        print("  [ok] P2 发布改直发")

    # P3：回评论直发
    if 'cmd.append("--confirm")' in text:
        print("  [skip] P3 已是直发")
    else:
        anchor = '''        cmd = [sys.executable, str(web_script), "reply",
               "--match", match, "--text", reply_text]'''
        if text.count(anchor) != 1:
            print(f"  [FAIL] P3 锚点命中 {text.count(anchor)}")
            return False
        text = text.replace(anchor, AUTO_REPLY)
        print("  [ok] P3 回评论改直发")

    # P4：REPLY_OK 分支
    if '直发已发出 to=' in text:
        print("  [skip] P4 已有 REPLY_OK 分支")
    else:
        anchor = '''        if "EMPTY_TEXT" in log_text:
            return "回复内容空着，发不出去。"'''
        if text.count(anchor) != 1:
            print(f"  [FAIL] P4 锚点命中 {text.count(anchor)}")
            return False
        new = anchor + '''

        if proc.returncode == 0 and "REPLY_OK" in log_text:
            # 直发模式（带 --confirm）一趟就走完，不会再回 READY_TO_REPLY
            m2 = _re.search(r"REPLY_OK to=(\\S*)", log_text)
            who2 = m2.group(1) if m2 else match
            try:
                pending_file.unlink(missing_ok=True)
            except Exception:  # noqa: BLE001 - 清暂存失败不影响已发出的事实
                pass
            logger.info("[reply_douyin_comment] 直发已发出 to=%s", who2)
            return f"回出去了：@{who2} ← {reply_text}"'''
        text = text.replace(anchor, new)
        print("  [ok] P4 加 REPLY_OK 分支")

    write(DRAW, text, bom)
    return True


def patch_schema():
    raw, bom = read(SCHEMA)
    d = json.loads(raw)
    if "douyin_post" in d:
        print("  [skip] schema 已有 douyin_post")
        return True
    d["douyin_post"] = {
        "type": "object",
        "description": "抖音发布与回评论的节奏",
        "items": {
            "confirm_before_publish": {
                "type": "bool",
                "default": False,
                "description": "发布/回评论前是否停一步等「发」的口令。默认 false=直接发",
            }
        },
    }
    write(SCHEMA, json.dumps(d, ensure_ascii=False, indent=2), True)
    print("  [ok] schema + douyin_post")
    return True


if __name__ == "__main__":
    ok = patch_text()
    ok = patch_schema() and ok
    sys.exit(0 if ok else 1)
