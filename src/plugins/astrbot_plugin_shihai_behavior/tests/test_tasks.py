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
    """只跑一次协程，模拟发送不等待外部 I/O。"""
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
        # 默认情境：16:00 下课、驿站 18:00 关门、步行 8 分钟
        self.engine = TaskEngine(self.root, send_text=self.send,
                                 sms_records_path=self.sms)

    async def send(self, text):
        self.sent.append(text)
        return True

    def task(self, serial=1):
        records = json.loads(self.sms.read_text(encoding="utf-8")) if self.sms.exists() else []
        records.append({"dedup": f"d{serial}", "ts": at(14) + serial,
                        "express": {"carrier": "测试快递"}})
        self.sms.write_text(json.dumps(records), encoding="utf-8")
        return self.engine.ingest_sms(at(15))[0]

    # ---------- 排期 ----------

    def test_departure_is_class_end_not_ten_minutes_early(self):
        """16:00 下课就是 16:00 出发，不是"提前十分钟"往教室外走。"""
        task = self.task()
        reply = self.engine.handle_text(f"确认 {task['id']}", at(15, 30))
        self.assertIn("16:00 出发", reply)
        self.assertNotIn("15:50 出发", reply)
        self.assertEqual(task["remind_at"], at(15, 50))

    def test_reminder_fires_at_window_start(self):
        task = self.task()
        self.engine.handle_text(f"确认 {task['id']}", at(15))
        self.assertEqual(immediate(self.engine.tick(at(15, 50))), [task["id"]])
        self.assertIn(f"已取 {task['id']}", self.sent[-1])
        self.assertEqual(task["status"], "reminded")

    # ---------- 关门前作废 ----------

    def test_confirm_near_closing_is_expired(self):
        """17:52 之后确认，走 8 分钟赶不到 18:00 关门，直接判过期。"""
        for serial, (hour, minute) in enumerate(((17, 52), (17, 56), (18, 10)), 1):
            with self.subTest(when=f"{hour}:{minute}"):
                task = self.task(serial=serial)
                reply = self.engine.handle_text(f"确认 {task['id']}", at(hour, minute))
                self.assertIn("来不及", reply)
                self.assertEqual(task["status"], "expired")

    def test_task_reported_after_closing_expires_today(self):
        """20:00 才补录快递：今天取不了，说明天再确认，而不是排到明天凌晨。"""
        task = self.task()
        reply = self.engine.handle_text(f"确认 {task['id']}", at(20))
        self.assertIn("来不及", reply)
        self.assertEqual(task["status"], "expired")

    def test_missed_reminder_is_not_sent_after_window(self):
        """排好以后没来得及提醒，到关门前已经赶不上，就不再补发一条。"""
        task = self.task()
        self.assertEqual(immediate(self.engine.tick(at(15))), [task["id"]])
        self.engine.handle_text(f"确认 {task['id']}", at(15, 30))
        self.assertEqual(immediate(self.engine.tick(at(17, 56))), [])
        self.assertEqual(task["status"], "expired")

    # ---------- 回执 ----------

    def test_everyday_messages_do_not_touch_tasks(self):
        """随口一句"行/收到/知道了"不再被当成确认取件。"""
        task = self.task()
        for message in ("这份作业完成了", "收到", "行", "知道了", "可以",
                        "还没取快递", "快递已取了吗？"):
            with self.subTest(message=message):
                self.assertIsNone(self.engine.handle_text(message, at(15)))
        self.assertEqual(task["status"], "pending_confirm")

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
        self.assertEqual(second["status"], "pending_confirm")

    def test_silent_when_no_active_task(self):
        """没有待办时不吃掉普通对话。"""
        self.assertIsNone(self.engine.handle_text("确认", at(15)))


if __name__ == "__main__":
    unittest.main()
