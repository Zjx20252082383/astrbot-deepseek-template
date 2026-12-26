"""「先说、等点头、照原样发」台账的回归测试。

他同意之后，发出去的必须是刚说的那一条，不许另起炉灶。

运行（仓库根）：
    python -m unittest discover -s src/plugins/astrbot_plugin_shihai_behavior/tests -v
"""

import importlib.util
import os
import tempfile
import time
import unittest
from pathlib import Path

PLUGIN = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location(
    "douyin_idea_under_test", PLUGIN / "modules" / "douyin_idea.py")
idea = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(idea)


class DouyinIdeaTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="shihai-idea-test-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        os.environ["SHIHAI_PLUGIN_DATA"] = str(self.root)
        idea.clear_idea()

    def tearDown(self):
        idea.clear_idea()
        os.environ.pop("SHIHAI_PLUGIN_DATA", None)

    # ---------------- 抓"想发" ----------------

    def test_chat_line_with_platform_and_intent_is_caught(self):
        line = "刚在二馆楼下看见一个人蹲着喂猫，我想发条抖音，拍那种蹲下来跟着猫走的镜头。"
        self.assertTrue(idea.is_idea_line(line))
        self.assertTrue(idea.note_from_line(line))
        self.assertIn("喂猫", idea.load_idea()["text"])

    def test_browsing_talk_is_not_caught(self):

        line = "抖音上刷到一个用 Blender 做天使的视频，做得挺细。"
        self.assertFalse(idea.is_idea_line(line))
        self.assertFalse(idea.note_from_line(line))
        self.assertEqual(idea.load_idea(), {})

    def test_silent_marker_never_saved(self):
        self.assertFalse(idea.note_from_line("我想发条抖音 [[SILENT]]"))
        self.assertEqual(idea.load_idea(), {})

    def test_proactive_idea_saved_without_platform_word(self):
        # 主动行为那条不必自带"抖音"两个字，它本来就是抖音念头
        line = "今天脑子木木的，想拍食堂窗口排队的那条长队，配一句熬过这周再说。"
        self.assertFalse(idea.is_idea_line(line))
        self.assertTrue(idea.save_idea(line, source="proactive"))
        self.assertIn("长队", idea.load_idea()["text"])

    def test_repeat_within_ten_minutes_keeps_one(self):
        line = "我想发条抖音，拍宿舍楼下那棵掉光了叶子的树。"
        self.assertTrue(idea.save_idea(line, source="chat"))
        self.assertFalse(idea.save_idea(line, source="chat"))
        self.assertEqual(idea.load_idea()["text"], line)

    # ---------------- 过期 ----------------

    def test_idea_expires_after_a_day(self):
        idea.save_idea("我想发条抖音，拍今晚食堂关灯那一下。", source="chat")
        p = idea._path()
        data = idea.json.loads(p.read_text(encoding="utf-8"))
        data["ts"] = time.time() - 25 * 3600
        p.write_text(idea.json.dumps(data, ensure_ascii=False), encoding="utf-8")
        self.assertEqual(idea.load_idea(), {})
        self.assertEqual(idea.idea_block(), "")

    # ---------------- 核对与放行 ----------------

    def test_same_topic_passes(self):
        said = "我想发条抖音：图书馆二楼窗台晒着太阳，有人趴在书上睡着，拍成慢镜头。"
        idea.save_idea(said, source="chat")
        caption = "冬天把人熬软了。图书馆二楼窗台，有人趴在书上睡着，光从背后过来。"
        self.assertGreaterEqual(
            idea.best_overlap(said, (caption, "", "", "")), idea.MIN_OVERLAP)

    def test_other_topic_is_blocked(self):
        said = "我想发条抖音：图书馆二楼窗台晒着太阳，有人趴在书上睡着，拍成慢镜头。"
        idea.save_idea(said, source="chat")
        caption = "食堂新出的糖醋里脊，酸甜刚好，值得单独发一条。"
        self.assertLess(idea.best_overlap(said, (caption, "", "", "")), idea.MIN_OVERLAP)
        msg = idea.drift_message(idea.load_idea()["text"])
        self.assertIn("图书馆", msg)
        self.assertIn("另一件事", msg)

    def test_field_elsewhere_counts_as_same_topic(self):
        # 她常把画面写进 draw_prompt、把话留在 caption：只比 caption 会误伤
        said = "我想发条抖音：操场跑道就剩一个人慢跑，拍黄昏下的跑道。"
        idea.save_idea(said, source="chat")
        caption = "天快黑了。"
        draw = "黄昏的操场跑道，一个人在慢跑，影子被拉得很长"
        self.assertLess(idea.best_overlap(said, (caption, "", "")), idea.MIN_OVERLAP)
        self.assertGreaterEqual(
            idea.best_overlap(said, (caption, draw, "")), idea.MIN_OVERLAP)

    def test_idea_block_quotes_original_words(self):
        said = "我想发条抖音，拍宿舍窗台上那盆快死的绿萝。"
        idea.save_idea(said, source="chat")
        block = idea.idea_block()
        self.assertIn("绿萝", block)
        self.assertIn("别换成别的", block)

    def test_clear_after_publish(self):
        idea.save_idea("我想发条抖音，拍下课铃响那一秒。", source="chat")
        idea.clear_idea()
        self.assertEqual(idea.load_idea(), {})


if __name__ == "__main__":
    unittest.main()
