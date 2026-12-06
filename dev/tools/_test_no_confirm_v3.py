# -*- coding: utf-8 -*-
"""NO_CONFIRM_V3 真跑测试：真调用 post_douyin / douyin_comment 函数体，只打桩外部副作用。"""
import asyncio
import json
import sys
import tempfile
import time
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
    def __init__(self, tmp: Path):
        self.tmp = tmp
        self.data_dir = tmp / "plugin_data"
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.config = {"douyin_post": {}}
        self.publish_calls = []
        self.browse_args = []
        self.image_calls = 0
        self.busy = ""

    def _browse_busy_text(self, log_text, extra):
        return self.busy

    async def _generate_image(self, prompt):
        self.image_calls += 1
        p = self.tmp / f"cover_{self.image_calls}.png"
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

    async def _publish_pending(self, pending_file, state_file, proj):
        self.publish_calls.append(str(pending_file))
        return "发出去了，在创作中心能看到。"

    async def _run_browse(self, args, timeout=0):
        self.browse_args.append(list(args))
        return ('COMMENT_RESULT:{"verified": true}', "")


def _project(tmp: Path):
    (tmp / "data" / "douyin_media").mkdir(parents=True, exist_ok=True)
    (tmp / "data" / "plugin_data").mkdir(parents=True, exist_ok=True)
    s = tmp / "scripts" / "douyin_post"
    s.mkdir(parents=True, exist_ok=True)
    (s / "web_douyin.py").write_text("# stub", encoding="utf-8")


def _run(me, tmp, **kw):
    args = dict(title="等一条消息的时候我在数云",
                caption="发出去之前总要停一下。",
                draw_prompt="窗边看云", mode="video", voice_tone="很轻")
    args.update(kw)
    with patch.object(draw, "get_astrbot_plugin_data_path",
                      return_value=str(tmp / "data" / "plugin_data")):
        return asyncio.run(draw.DrawMixin.post_douyin(me, None, **args))


def _new():
    tmp = Path(tempfile.mkdtemp())
    _project(tmp)
    return tmp, FakeSelf(tmp)


@case
def t1_一次调用就发():
    tmp, me = _new()
    out = _run(me, tmp)
    assert me.publish_calls, "没进发布链路"
    assert "发出去了" in out, out


@case
def t2_带新文案也直接发():
    tmp, me = _new()
    out = _run(me, tmp, title="新的一天", caption="风停了。")
    assert me.publish_calls and "发出去了" in out, out


@case
def t3_空文案复用旧草稿():
    tmp, me = _new()
    media = tmp / "data" / "douyin_media"
    vid = tmp / "old.mp4"
    vid.write_bytes(b"\x00" * 1024)
    (media / ".pending_post.json").write_text(json.dumps({
        "video": str(vid), "title": "上次那条", "caption": "上次的文案",
        "ts": time.time()}, ensure_ascii=False), encoding="utf-8")
    out = _run(me, tmp, caption="")
    assert me.publish_calls, "没复用草稿"
    assert me.image_calls == 0, "复用草稿却又重新画图了"
    assert "发出去了" in out, out


@case
def t4_草稿过期不复用():
    tmp, me = _new()
    media = tmp / "data" / "douyin_media"
    vid = tmp / "old.mp4"
    vid.write_bytes(b"\x00" * 1024)
    (media / ".pending_post.json").write_text(json.dumps({
        "video": str(vid), "title": "", "caption": "很久以前",
        "ts": time.time() - 12 * 3600}, ensure_ascii=False), encoding="utf-8")
    out = _run(me, tmp, caption="")
    assert not me.publish_calls and "文案是空的" in out, out


@case
def t5_冷却中不绕():
    tmp, me = _new()
    (tmp / "data" / "douyin_media" / ".last_post.json").write_text(
        json.dumps({"last_ts": time.time() - 3600}), encoding="utf-8")
    out = _run(me, tmp)
    assert "还差" in out and not me.publish_calls, out


@case
def t6_没草稿也没文案():
    tmp, me = _new()
    out = _run(me, tmp, caption="")
    assert "文案是空的" in out and not me.publish_calls, out


@case
def t7_图文模式明确拒掉():
    tmp, me = _new()
    out = _run(me, tmp, mode="image")
    assert "图文" in out and not me.publish_calls, out


@case
def t8_评论一次到底():
    tmp, me = _new()
    out = asyncio.run(draw.DrawMixin.douyin_comment(
        me, None, video_id="7541234567890123456", text="这条说得挺对的"))
    assert "评出去了" in out, out
    assert any("--confirm" in a for a in me.browse_args), me.browse_args


@case
def t9_签名里没有confirm了():
    import inspect
    for fn in (draw.DrawMixin.post_douyin, draw.DrawMixin.douyin_comment,
               draw.DrawMixin.douyin_ask, draw.DrawMixin.reply_douyin_comment):
        assert "confirm" not in inspect.signature(fn).parameters, fn.__name__


def main():
    ok, bad = 0, []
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
