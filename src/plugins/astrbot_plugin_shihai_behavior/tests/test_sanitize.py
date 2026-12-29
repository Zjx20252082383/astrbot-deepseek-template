# -*- coding: utf-8 -*-
"""括号/时间戳清洗回归：独白要剥，编号和出处要留。"""

import sys
import unittest
from pathlib import Path

PLUGIN = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PLUGIN))

import sanitize  # noqa: E402


class ParenTests(unittest.TestCase):
    def test_inner_monologue_stripped(self):
        self.assertEqual(
            sanitize._strip_paren_blocks("好的（其实我有点紧张）"), "好的")

    def test_pickup_code_kept(self):
        s = "取件码（6-4-311）今天有效"
        self.assertEqual(sanitize._strip_paren_blocks(s), s)

    def test_reference_kept(self):
        for s in ("结论（详见表3）", "（参见图 2）", "（来源：驿站短信）", "（第3章）"):
            with self.subTest(s=s):
                self.assertIn("（", sanitize._strip_paren_blocks(s))

    def test_url_file_version_book_kept(self):
        for s in ("看（https://x.com/a）", "文件在（README.md）",
                  "版本（v4.14.6）", "书名（《知否》）"):
            with self.subTest(s=s):
                self.assertIn("（", sanitize._strip_paren_blocks(s))

    def test_half_width_english_abbr_kept(self):
        s = "use the (API) key"
        self.assertEqual(sanitize._strip_paren_blocks(s), s)

    def test_long_block_not_exempt_just_for_a_code(self):
        inner = "我" * 90 + " 6-4-311"
        out = sanitize._strip_paren_blocks("前缀（" + inner + "）后缀")
        self.assertNotIn("6-4-311", out)

    def test_timestamp_stripped(self):
        self.assertEqual(
            sanitize.sanitize_meta_lines("〔12-28 17:30〕你好"), "你好")


if __name__ == "__main__":
    unittest.main()
