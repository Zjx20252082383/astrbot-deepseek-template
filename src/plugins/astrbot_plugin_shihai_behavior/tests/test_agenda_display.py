"""晨报展示层清洗：只去口述指令壳，不改承诺账本原文。"""

import importlib.util
import unittest
from pathlib import Path

PLUGIN = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "agenda_check_under_test", PLUGIN / "modules" / "agenda_check.py"
)
agenda = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(agenda)


class AgendaDisplayTest(unittest.TestCase):
    def test_remove_reminder_instructions(self):
        raw = (
            "图书馆前台值班 提他一句（周二 12-29 17:30）"
            "我不催，到点我自己记着说一声。"
        )
        self.assertEqual(agenda.display_text(raw), "图书馆前台值班（周二 12-29 17:30）")

    def test_strip_duplicate_trailing_time(self):
        raw = "图书馆前台值班（周二 12-29 17:30）"
        self.assertEqual(agenda.strip_trailing_time_paren(raw), "图书馆前台值班")

    def test_keep_actual_request_content(self):
        raw = "跟老师说一声请假的事"
        self.assertEqual(agenda.display_text(raw), raw)


if __name__ == "__main__":
    unittest.main()
