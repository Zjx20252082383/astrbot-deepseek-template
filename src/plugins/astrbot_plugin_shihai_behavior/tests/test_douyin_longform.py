# -*- coding: utf-8 -*-
"""抖音长文草稿台账：存取、确认/放弃口令、过期与截断。"""

import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

PLUGIN = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PLUGIN / "modules"))

import douyin_longform as lf  # noqa: E402


class LongformTests(unittest.TestCase):
    def setUp(self):
        self._old_env = os.environ.get("SHIHAI_PLUGIN_DATA")
        self._tmp = tempfile.TemporaryDirectory(prefix="shihai-longform-test-")
        os.environ["SHIHAI_PLUGIN_DATA"] = self._tmp.name
        lf.clear_draft()

    def tearDown(self):
        lf.clear_draft()
        self._tmp.cleanup()
        if self._old_env is None:
            os.environ.pop("SHIHAI_PLUGIN_DATA", None)
        else:
            os.environ["SHIHAI_PLUGIN_DATA"] = self._old_env

    def test_save_and_load(self):
        d = lf.save_draft("正文" * 10, title="标题", anchor="某条视频")
        self.assertIsNotNone(d)
        self.assertEqual(d["status"], "pending")
        self.assertTrue(d["id"].startswith("lf_"))
        got = lf.load_draft()
        self.assertEqual(got["caption"], "正文" * 10)
        self.assertEqual(got["title"], "标题")

    def test_empty_caption_rejected(self):
        self.assertIsNone(lf.save_draft("   "))
        self.assertEqual(lf.load_draft(), {})

    def test_caption_truncated(self):
        d = lf.save_draft("字" * (lf.CAPTION_MAX + 50))
        self.assertTrue(d["truncated"])
        self.assertEqual(len(d["caption"]), lf.CAPTION_MAX)

    def test_approve_and_clear(self):
        lf.save_draft("一篇长文")
        d = lf.approve()
        self.assertEqual(d["status"], "approved")
        self.assertEqual(lf.load_draft()["status"], "approved")
        lf.clear_draft()
        self.assertEqual(lf.load_draft(), {})

    def test_approve_without_draft(self):
        self.assertIsNone(lf.approve())

    def test_discard_text(self):
        for s in ("不发了", "先不发", "取消发布"):
            self.assertTrue(lf.is_discard_text(s), s)
        self.assertFalse(lf.is_discard_text("算了下时间"))

    def test_approval_text(self):
        for s in ("发", "发吧", "可以发", "确认发布", "就发这条", "直接发出去", "发抖音"):
            self.assertTrue(lf.is_approval_text(s), s)
        for s in ("发什么", "怎么发", "先别发", "不发了", "我想发抖音但还没写完", "等会再说"):
            self.assertFalse(lf.is_approval_text(s), s)

    def test_expired(self):
        lf.save_draft("旧稿")
        p = lf._path()
        data = json.loads(p.read_text(encoding="utf-8"))
        data["ts"] = time.time() - (lf.MAX_AGE_H + 1) * 3600
        p.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        self.assertEqual(lf.load_draft(), {})

    def test_preview_has_body_and_commands(self):
        d = lf.save_draft("具体议题正文", title="题目")
        text = lf.preview_text(d)
        self.assertIn("具体议题正文", text)
        self.assertIn("回「发」", text)
        self.assertNotIn("lf_", text)

    def test_request_block_only_on_approval(self):
        lf.save_draft("这是一篇足够长的议题正文。")
        self.assertEqual(lf.request_block("今天天气不错"), "")
        self.assertEqual(lf.load_draft()["status"], "pending")

        block = lf.request_block("发吧")
        self.assertIn("post_douyin", block)
        self.assertIn("这是一篇足够长的议题正文。", block)
        self.assertIn("lead_text", block)
        self.assertEqual(lf.load_draft()["status"], "approved")

    def test_request_block_empty_without_draft(self):
        self.assertEqual(lf.request_block("发"), "")

    def test_mark_published_clears_matching(self):
        body = "发布时用的是同一篇长文正文，分段和标点都在。" * 3
        lf.save_draft(body)
        lf.approve()
        self.assertTrue(lf.mark_published(body))
        self.assertEqual(lf.load_draft(), {})

    def test_mark_published_keeps_unrelated_video(self):
        lf.save_draft("长文草稿：讨论 AI 时代人的价值。" * 2)
        lf.approve()
        self.assertFalse(lf.mark_published("另一条翻唱短视频的描述"))
        self.assertNotEqual(lf.load_draft(), {})

    def test_mark_published_requires_approved(self):
        body = "还没确认的草稿正文。"
        lf.save_draft(body)
        self.assertFalse(lf.mark_published(body))
        self.assertEqual(lf.load_draft()["status"], "pending")

    def test_discard_clears(self):
        lf.save_draft("不要了的草稿")
        block = lf.discard_block("不发了")
        self.assertIn("草稿已放弃", block)
        self.assertEqual(lf.load_draft(), {})
        self.assertEqual(lf.discard_block("今天天气不错"), "")


if __name__ == "__main__":
    unittest.main()
