# -*- coding: utf-8 -*-
"""NO_CONFIRM 真跑测试：真调用 post_douyin / douyin_comment 的函数体，只打桩外部副作用。

不是 AST/正则检查，也不是 py_compile：每个用例都把 async 函数真执行一遍，
断言她实际会收到的回话和是否真的进了发布链路。
"""
import asyncio
import json
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

PLUGIN_DIR = Path(r"E:\Users\zjx\Desktop\deepseek接QQ小号\data\plugins\astrbot_plugin_shihai_behavior")
sys.path.insert(0, str(PLUGIN_DIR))
import draw  # noqa: E402

CASES = []

def case(fn):
    CASES.append(fn)
    return fn


class FakeSelf:
    """只有 post_douyin 用得到的那几个口。"""

    def __init__(self, tmp: Path, auto_send: bool = True):
        self.tmp = tmp
        self.data_dir = tmp / "plugin_data"
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.config = {"douyin_post": {"confirm_before_publish": not auto_send}}
        self.publish_calls = []
        self.browse_args = []
        self.busy = ""

    # --- 真假混合 ---
    def _douyin_auto_send(self):
        return draw.DrawMixin._douyin_auto_send(self)

    def _browse_busy_text(self, log_text, extra):
        return self.busy

    async def _generate_image(self, prompt):
        p = self.tmp / "cover.png"
        p.write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 64)
        return p

    def _resolve_sing_audio(self, sing_path, proj):
        return None

    def _spoken_default(self, caption):
        return caption[:20]

    def _spoken_text(self, s):
        return s

    async def _tts_to_file(self, text, path):
        Path(path).write_bytes(b"RIFF" + b"a" * 2048)

    def _build_lead_plus_song(self, a, b, c):
        Path(c).write_bytes(b"RIFF" + b"a" * 2048)

    def _build_voice_video(self, img, audio, out):
        Path(out).write_bytes(b"\x00\x00\x00\x20ftyp" + b"v" * 1024)

    async def _confirm_pending_post(self, pending_file, state_file, proj):
        self.publish_calls.append(str(pending_file))
        return "发出去了，在创作中心能看到。"

    async def _run_browse(self, args, timeout=0):
        self.browse_args.append(list(args))
        return ("COMMENT_RESULT:{\"verified\": true}", "")

    def _user_text(self, event):
        return "发"


def _project(tmp: Path):
    """造一个最小工程目录：脚本存在、media 目录存在。"""
    (tmp / "data" / "douyin_media").mkdir(parents=True, exist_ok=True)
    s = tmp / "scripts" / "douyin_post"
    s.mkdir(parents=True, exist_ok=True)
    (s / "web_douyin.py").write_text("# stub", encoding="utf-8")
    (tmp / "data" / "plugin_data" / "shihai").mkdir(parents=True, exist_ok=True)


def _run(me, confirm, auto_send=True, tmp=None, **kw):
    tmp = tmp or Path(tempfile.mkdtemp())
    _project(tmp)
    (tmp / "data" / "plugin_data").mkdir(parents=True, exist_ok=True)
    args = dict(title="等一条消息的时候我在数云",
                caption="发出去之前总要停一下。",
                draw_prompt="窗边看云", mode="video", voice_tone="很轻")
    args.update(kw)
    with patch.object(draw, "get_astrbot_plugin_data_path",
                      return_value=str(tmp / "data" / "plugin_data")):
        return asyncio.run(draw.DrawMixin.post_douyin(me, None, confirm=confirm, **args))


@case
def t1_confirm_true_直接发():
    """病根：她传 confirm=True 时必须直接进发布链路，不能再停。"""
    tmp = Path(tempfile.mkdtemp())
    me = FakeSelf(tmp)
    out = _run(me, confirm=True)
    assert me.publish_calls, "confirm=True 没进发布链路"
    assert "停在发送前" not in out, f"还在等口令：{out}"
    assert "发出去了" in out, out


@case
def t2_confirm_false_也直接发():
    tmp = Path(tempfile.mkdtemp())
    me = FakeSelf(tmp)
    out = _run(me, confirm=False)
    assert me.publish_calls and "发出去了" in out, out


@case
def t3_开关关掉时保守回两步():
    """把 confirm_before_publish 设 true 仍能退回旧两步（给她留个手刹）。"""
    import subprocess
    tmp = Path(tempfile.mkdtemp())
    me = FakeSelf(tmp, auto_send=False)

    class R:
        returncode = 0
        stdout = "READY_TO_PUBLISH"
        stderr = ""
    with patch.object(subprocess, "run", return_value=R()):
        out = _run(me, confirm=False, auto_send=False)
    assert "停在发布前" in out, out
    assert not me.publish_calls


@case
def t4_冷却中不给自己绕过去():
    tmp = Path(tempfile.mkdtemp())
    _project(tmp)
    import time
    (tmp / "data" / "douyin_media" / ".last_post.json").write_text(
        json.dumps({"last_ts": time.time() - 3600}), encoding="utf-8")
    me = FakeSelf(tmp)
    out = _run(me, confirm=True, tmp=tmp)
    assert "还差" in out and not me.publish_calls, out


@case
def t5_空文案不应进发布链():
    tmp = Path(tempfile.mkdtemp())
    me = FakeSelf(tmp)
    out = _run(me, confirm=True, caption="")
    assert "文案是空的" in out and not me.publish_calls, out


@case
def t6_图文模式明确拒掉():
    tmp = Path(tempfile.mkdtemp())
    me = FakeSelf(tmp)
    out = _run(me, confirm=True, mode="image")
    assert "图文" in out and not me.publish_calls, out


@case
def t7_评论一次到底带confirm参数():
    """douyin_comment 真调用：不应停在「填好不发」，命令里要有 --confirm。"""
    tmp = Path(tempfile.mkdtemp())
    me = FakeSelf(tmp)
    with patch.object(draw, "Path", draw.Path):
        out = asyncio.run(draw.DrawMixin.douyin_comment(
            me, None, video_id="7541234567890123456", text="这条说得挺对的"))
    assert "评出去了" in out, out
    assert "没发" not in out, out
    assert any("--confirm" in a for a in me.browse_args), me.browse_args


@case
def t8_评论无confirm参数也不拦():
    tmp = Path(tempfile.mkdtemp())
    me = FakeSelf(tmp)
    out = asyncio.run(draw.DrawMixin.douyin_comment(me, None, confirm=True,
                                                 video_id="7541234567890123456",
                                                 text="补一句"))
    assert "这次没发" not in out, f"confirm=True 又被闸了：{out}"
    assert "评出去了" in out, out


def main():
    ok = 0
    bad = []
    for fn in CASES:
        try:
            fn()
            ok += 1
            print(f"[PASS] {fn.__name__}")
        except AssertionError as e:
            bad.append(fn.__name__)
            print(f"[FAIL] {fn.__name__}: {e}")
        except Exception as e:  # noqa: BLE001
            bad.append(fn.__name__)
            print(f"[ERROR] {fn.__name__}: {type(e).__name__}: {e}")
    print(f"\n{ok}/{len(CASES)} 通过")
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())
