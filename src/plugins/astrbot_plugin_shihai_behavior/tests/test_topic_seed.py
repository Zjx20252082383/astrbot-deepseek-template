# -*- coding: utf-8 -*-
"""topic_seed 的离线用例：素材只认真实记录，且能判断"这句话落没落到某一条上"。

    1) 只上桌真素材：刷过的视频（跳过没搜进去的搜索页）、她自己写的、本子上想做的；
    太旧的不给，最近说过的（skip）不再上桌。
    2) 提示块分两种：自己起头（要求落到具体一条）vs 刚聊过（只当顺口想起来）。
    3) 生成后核对：编的、空的都核不住；真提到那条的细节才算落地。
"""
import json
import os
import tempfile
import time
import unittest
from pathlib import Path

from modules import topic_seed as ts


def _write(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


class TopicSeedTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        now = time.time()
        _write(self.root / ts.DOUYIN_FILE, {"items": [
            # 太旧：二十天前刷的，不许再当"我刷到"
            {"at": now - 20 * 86400, "briefs": ["很久以前刷到的一条旧视频标题啊"], "off_target": False},
            {"at": now - 3 * 3600, "briefs": ["探访兔娘之家，本期嘉宾兔娘"],
             "off_target": False},
            # 搜索页没搜进去：off_target
            {"at": now - 3600, "briefs": ["一个人待着的文案合集"], "off_target": True},
            {"at": now - 6 * 3600, "briefs": ["47分钟纯享版音乐合集，戴上耳机"],
             "off_target": False},
        ]})
        rows = [
            {"when": time.strftime("%Y-%m-%d %H:%M", time.localtime(now - 9 * 86400)),
             "label": "给自己记一笔", "text": "九天前写的话不该再上桌了，太旧。"},
            {"when": time.strftime("%Y-%m-%d %H:%M", time.localtime(now - 2 * 86400)),
             "label": "给昨天的自己批一句",
             "text": "卡就卡呗，反正数到二十几卡住也不是头一回，重来又不丢人。"},
        ]
        with open(self.root / ts.LEDGER_FILE, "w", encoding="utf-8") as fh:
            for r in rows:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
        self.seed = ts.TopicSeed(
            self.root,
            book_fn=lambda: [{"want": "把鲸鱼娘的尾巴画得软一点"}])
        self.seed.events_fn = lambda: ["09:45 收到一条圆通的取件短信"]

    def tearDown(self):
        self.tmp.cleanup()

    def test_only_real_fresh_material(self):
        rows = self.seed.candidates()
        texts = " ".join(r["text"] for r in rows)
        self.assertIn("兔娘", texts)                 # 三天内刷到的
        self.assertIn("卡就卡呗", texts)               # 两天前自己写的
        self.assertIn("尾巴画得软一点", texts)          # 本子上想做的
        self.assertNotIn("很久以前", texts)             # 二十天前的不给
        self.assertNotIn("一个人待着", texts)           # 没搜进去的搜索页不给
        self.assertNotIn("九天前", texts)               # 太旧的账不给
        self.assertLessEqual(len(rows), ts.MAX_ITEMS)

    def test_skip_removes_recently_used(self):
        first = self.seed.candidates()[0]
        again = self.seed.candidates(skip={first["key"]})
        self.assertNotIn(first["key"], [r["key"] for r in again])

    def test_block_opening_vs_ongoing(self):
        opening, rows = self.seed.block()
        self.assertTrue(rows)
        self.assertIn("轮到你起个话头", opening)
        self.assertIn("[[SILENT]]", opening)          # 提不起兴致可以不硬找
        self.assertIn("不许写成你亲眼看见", opening)      # 刷到的不许说成在场
        ongoing, _ = self.seed.block(ongoing=True)
        self.assertIn("顺口想起来", ongoing)
        self.assertNotIn("轮到你起个话头", ongoing)

    def test_block_empty_when_nothing_real(self):
        bare = ts.TopicSeed(self.root / "nothing")
        block, rows = bare.block()
        self.assertEqual((block, rows), ("", []))

    def test_matched_accepts_detail_and_rejects_empty(self):
        _, rows = self.seed.block()
        hit = ts.TopicSeed.matched(rows, "我刷到一个探访兔娘之家的视频，看着挺热闹的")
        self.assertEqual(len(hit), 1)
        self.assertIn("兔娘", hit[0]["text"])
        # 只有感受、没有具体东西：核不住
        self.assertEqual(ts.TopicSeed.matched(rows, "就是有点想跟你说说话，你今天还好吗"), [])
        # 编的：跟任何一条都对不上
        self.assertEqual(ts.TopicSeed.matched(rows, "我今天在食堂碰见一只橘猫，它一直跟着我"), [])


if __name__ == "__main__":
    unittest.main()
