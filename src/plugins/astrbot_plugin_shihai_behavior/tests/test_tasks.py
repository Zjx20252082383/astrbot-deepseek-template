"""生活任务回归测试：下课即出发、关门前作废、明确回执。

移植自队友 fix/personality-tuning 的 11 项用例（dc8aa6e），按当前实现重写：
现在的排期口径是"下课那一刻才出发 + 步行预算"，函数签名和话术都跟他那版不同，
原用例不能直接跑，但每条断言意图都保留下来。

运行（仓库根）：
    python -m unittest discover -s src/plugins/astrbot_plugin_shihai_behavior/tests -v
"""

import json
import runpy
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

PLUGIN = Path(__file__).resolve().parents[1]
TaskEngine = runpy.run_path(str(PLUGIN / "behavior" / "tasks.py"))["TaskEngine"]


def at(hour, minute=0, day=20):
    return datetime(2026, 12, day, hour, minute).timestamp()


def immediate(coroutine):
    """只跑一次协程，模拟发送不等待外部 I/O。
"""
    try:
        coroutine.send(None)
    except StopIteration as result:
        return result.value
    finally:
        coroutine.close()
    raise AssertionError("模拟发送不应等待外部 I/O")


class TaskTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="shihai-task-test-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.sms = self.root / "sms.json"
        self.sent = []
        # 默认情境：驿站 18:00 关门、步行 8 分钟、关门前 90 分钟动身。

        self.engine = TaskEngine(self.root, send_text=self.send,
                                 sms_records_path=self.sms)
        self.engine.set_context(station_close="18:00", walk_minutes=8)

    async def send(self, text):
        self.sent.append(text)
        return True

    def task(self, serial=1, when=None):
        """造一条快递短信喂给引擎，返回它建出来的待办。
"""
        when = at(14) + serial if when is None else when
        records = json.loads(self.sms.read_text(encoding="utf-8")) if self.sms.exists() else []
        records.append({"dedup": f"d{serial}", "ts": when,
                        "express": {"carrier": "测试快递"}})
        self.sms.write_text(json.dumps(records), encoding="utf-8")
        return self.engine.ingest_sms(when)[0]

    # ---------- 排期 ----------

    def test_no_class_end_knob_anymore(self):
        """情境里不再有下课时间：不接课表就按关门前 90 分钟动身。
"""
        self.assertNotIn("class_end", self.engine.context)
        task = self.task()
        self.assertEqual(task["status"], "planned")
        self.assertIn("16:30 去取", task["plan_reason"])
        self.assertIn("今天没课", task["plan_reason"])
        self.assertEqual(task["remind_at"], at(16, 20))

    def test_reminder_fires_at_window_start(self):
        """短信一到就排好期，不需要他先回「确认」，到点必须响。
"""
        task = self.task()
        self.assertEqual(immediate(self.engine.tick(at(16, 20))), [task["id"]])

        self.assertIn("取到了", self.sent[-1])
        self.assertNotIn("tk_", self.sent[-1])
        self.assertEqual(task["status"], "reminded")

    def test_card_has_no_task_id_and_accepts_human_reply(self):
        """任务卡不再甩编号，回一句「取吧」就能排上。
"""
        task = self.task()
        card = self.engine.format_card(task, {})
        self.assertNotIn("tk_", card)
        self.assertIn("取吧", card)

    def test_human_reply_with_pickup_code_picks_that_task(self):
        """两条待办时用取件码点名，不用报编号。
"""
        first = self.task(serial=1)
        second = self.task(serial=2)
        first["evidence"]["pickup"] = "3-4-2224"
        second["evidence"]["pickup"] = "7-2-405"
        for t in (first, second):
            t["status"] = "awaiting_confirm"
        reply = self.engine.handle_text("3-4-2224 取吧", at(15, 20))
        self.assertIsNotNone(reply)
        self.assertNotIn("条待办", reply)      # 没有反问
        self.assertNotEqual(first["status"], "awaiting_confirm")
        self.assertEqual(second["status"], "awaiting_confirm")

    def test_departure_uses_schedule_when_available(self):
        """有课表时按当天最后一节课下课点出发。
"""
        class FakeSchedule:
            def current_week(self, now):
                return 17

            def courses_of(self, week, weekday):
                return [{"name": "大物"}]

            def span(self, course):
                return "15:10", "16:45"

        self.engine.schedule = FakeSchedule()
        task = self.task()
        self.assertIn("16:45 出发", task["plan_reason"])
        self.assertEqual(task["remind_at"], at(16, 35))

    # ---------- 关门前作废 ----------

    def test_late_sms_near_closing_is_expired(self):
        """17:52 之后才到的快递短信，走 8 分钟赶不到 18:00 关门，直接判过期。
"""
        for serial, (hour, minute) in enumerate(((17, 52), (17, 56), (18, 10)), 1):
            with self.subTest(when=f"{hour}:{minute}"):
                task = self.task(serial=serial, when=at(hour, minute))
                self.assertEqual(task["status"], "expired")
                self.assertIsNone(task["remind_at"])

    def test_task_reported_after_closing_expires_today(self):
        """20:00 才补录快递：今天取不了，说明天再说，而不是排到明天凌晨。
"""
        task = self.task(when=at(20))
        self.assertEqual(task["status"], "expired")

    def test_missed_reminder_is_not_sent_after_window(self):
        """排好以后没来得及提醒，到关门前已经赶不上，就不再补发一条。
"""
        task = self.task()
        self.assertEqual(immediate(self.engine.tick(at(15))), [task["id"]])
        self.engine.handle_text(f"确认 {task['id']}", at(15, 30))
        self.assertEqual(immediate(self.engine.tick(at(17, 56))), [])
        self.assertEqual(task["status"], "expired")

    # ---------- 回执 ----------

    def test_everyday_messages_do_not_touch_tasks(self):
        """随口一句"行/收到/知道了"不再被当成确认取件。
"""
        task = self.task()
        for message in ("这份作业完成了", "收到", "行", "知道了", "可以",
                        "还没取快递", "快递已取了吗？"):
            with self.subTest(message=message):
                self.assertIsNone(self.engine.handle_text(message, at(15)))


        self.assertEqual(task["status"], "planned")

    def test_multiple_tasks_require_task_id(self):
        self.task(serial=1)
        self.task(serial=2)
        for reply in ("确认", "已取", "忽略", "延后"):
            with self.subTest(reply=reply):
                self.assertIn("条待办", self.engine.handle_text(reply, at(15)))

    def test_done_with_task_id_archives_only_that_task(self):
        first = self.task(serial=1)
        second = self.task(serial=2)
        self.assertIn("已归档", self.engine.handle_text(f"已取 {first['id']}", at(15)))
        self.assertEqual(first["status"], "archived")
        # 另一条没被顺手归档：它仍在自动排好的状态上等提醒
        self.assertEqual(second["status"], "planned")

    def test_silent_when_no_active_task(self):
        """没有待办时不吃掉普通对话。
"""
        self.assertIsNone(self.engine.handle_text("确认", at(15)))


if __name__ == "__main__":
    unittest.main()
