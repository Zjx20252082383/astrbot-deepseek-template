import base64
import contextlib
import io
import json
import os
import secrets
import socket
import ssl
import sys
import unittest
from email.message import Message
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "plugins"))
from astrbot_plugin_shihai.mind.state import MindState
from astrbot_plugin_shihai_guard.guard.persona import style_params
import zhizhang_core as core
import zhizhang_service as service

CONFIG = ("https://model.invalid/v1", "test-key", "test-model")
ENV = {"ZHIZHANG_VERIFIED": "1", "ZHIZHANG_OWNER_TOKEN": "x"*40,
       "ZHIZHANG_APPROVED_PROVIDER": CONFIG[0], "ZHIZHANG_APPROVED_MODEL": CONFIG[2],
       "ZHIZHANG_RETENTION": "仅本机测试"}
POLICY = base64.b64encode(f"{CONFIG[0]}\n{CONFIG[2]}\n仅本机测试".encode()).decode()
ANSWER = '{"refs":["M0"],"style":"plain","insight":"pace"}'


def payload(**changes):
    return dict({"request_id": secrets.token_urlsafe(16) + "==", "type": "follow_up",
                 "month": "2026-12", "version": 4, "platform": "combined", "basis": "daily",
                 "voice": "friendly", "intent": "amount", "topic": "外卖",
                 "metrics": [{"id": "M0", "code": "current", "amount": 33600, "count": 14}]},
                **changes)


class AnalysisTests(unittest.TestCase):
    def dialogue(self, **changes):
        data = payload(type="consult", format="dialogue", question="那还有别的办法吗？",
                       constraints={"protected": {"shopping": "all", "living": "all"},
                                    "keep": ["外卖", "奶茶"], "rejected": ["price", "track", "meal"],
                                    "exceptions": {"meal": "周末"}},
                       metrics=[{"code": "shopping", "amount": 42000, "count": 1},
                                {"code": "living", "amount": 30000, "count": 1},
                                {"code": "food", "amount": 72000, "count": 35},
                                {"code": "delivery", "amount": 48000, "count": 20},
                                {"code": "canteen", "amount": 12000, "count": 10},
                                {"code": "tea", "amount": 6000, "count": 4},
                                {"code": "dinner", "amount": 6000, "count": 1}])
        del data["intent"]
        return {**data, **changes}

    def test_shared_model_streams_and_continues_after_both_tools(self):
        import tempfile
        data = self.dialogue(context=[], constraints={}, question="这个月钱花在哪了？下月想省300元，怎么做？")
        for base, model in [("https://api.deepseek.com", "deepseek-v4-pro"),
                            ("https://example.invalid/compatible-mode/v1", "deepseek-v4.1-flash-1017")]:
            calls = []
            def respond(req, timeout):
                calls.append(json.loads(req.data))
                index = len(calls)
                if index == 1:
                    delta = {"tool_calls": [{"index": 0, "id": "a", "function": {
                        "name": "calculate", "arguments": json.dumps({"expressions": ["shopping+living"]})}}]}
                elif index == 2:
                    delta = {"tool_calls": [{"index": 0, "id": "b", "function": {
                        "name": "simulate_spending", "arguments": json.dumps({
                            "goal": 300, "changes": [{"category": "delivery", "replace": 5, "with_category": "canteen"}]})}}]}
                else:
                    delta = {"content": "先看**外卖**。"}
                event = {"choices": [{"delta": delta, "finish_reason": "stop" if index == 3 else "tool_calls"}]}
                response = io.BytesIO(b"data: " + json.dumps(event).encode() + b"\n\ndata: [DONE]\n")
                response.status = 200
                return response

            with tempfile.TemporaryDirectory() as tmp, patch.object(service, "build_opener") as opener:
                opener.return_value.open.side_effect = respond
                approved = (base, "synthetic", model, "test")
                budget = core.TeamBudget(Path(tmp))
                parts = []
                result = service.provider(approved, service.dialogue_messages(data, "系统"),
                                          budget=budget, dialogue=True, values=service.dialogue_values(data),
                                          emit=parts.append)
                self.assertEqual(result, "先看**外卖**。")
                self.assertEqual(parts, [result])
                self.assertEqual(len(calls), 3)
                self.assertTrue(all(c["model"] == model and c["stream"] for c in calls))
                self.assertEqual(calls[0]["messages"][-1]["content"], data["question"])
                self.assertEqual(calls[0]["tools"], service.TOOLS)
                self.assertEqual(calls[1]["messages"][-1]["tool_call_id"], "a")
                self.assertEqual(calls[2]["messages"][-1]["tool_call_id"], "b")
                self.assertIn("720", calls[1]["messages"][-1]["content"])
                self.assertNotIn("error", calls[2]["messages"][-1]["content"])
                self.assertIn("60", calls[2]["messages"][-1]["content"])
                self.assertIn("日常生活", calls[2]["messages"][-1]["content"])
                self.assertNotIn("tools", calls[2])
                if base.endswith("/v1"):
                    self.assertNotIn("thinking", calls[0])

    def test_device_binding_survives_restart_and_revocation(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            access = core.DeviceAccess(directory, "小满")
            access.publish_code()
            code = (directory / "pairing.txt").read_bytes()
            token = access.redeem(code)
            self.assertFalse(access.redeem(code))
            self.assertEqual(len(token), 43)
            restarted = core.DeviceAccess(directory, "小满")
            restarted.publish_code()
            self.assertTrue(restarted.accepts(token))
            restarted.revoke(token)
            self.assertFalse(access.accepts(token))
            self.assertTrue((directory / "pairing.txt").exists())

    def test_dialogue_open_expression_and_one_call(self):
        for text in ("嗯，明白了。", "外卖共480元。", "时间也有价值。", "可以把常用物品放在门口，避免临时买重。"):
            data = self.dialogue()
            model = Mock(return_value=json.dumps({"comment": text, "extra": "private-marker"}))
            cues = service.ExpressionSource(lambda: ("gentle", ["brief", "private-marker"]))
            result = service.analyze(data, model, cues)
            self.assertEqual(result, {"request_id": data["request_id"], "version": 4, "comment": text})
            model.assert_called_once()
            system, user = model.call_args.args[0]
            self.assertIn(service.EXPRESSION_CUES["gentle"], system["content"])
            self.assertIn(service.WRITING_CUES["brief"], system["content"])
            self.assertNotIn("private-marker", str(system))
            self.assertNotIn("idea", system["content"])
            self.assertEqual(json.loads(user["content"]), {k: v for k, v in data.items()
                                                            if k not in ("request_id", "version")})

    def test_combined_spending_review_and_goal(self):
        data = self.dialogue(question="这个月的钱花在哪了？下月想省300元，有什么具体建议？",
                             constraints={"goal": 30000, "trial": True})
        reply = {"comment": "先看看购物里有没有能推迟的东西。"}
        model = Mock(return_value=json.dumps(reply))
        result = service.analyze(data, model)
        model.assert_called_once()
        system, user = model.call_args.args[0]
        self.assertIn("按账单核算", system["content"])
        self.assertEqual(json.loads(user["content"])["constraints"]["goal"], 30000)
        self.assertEqual(result["comment"], reply["comment"])

    def test_free_dialogue_uses_approved_context_and_does_not_script_advice(self):
        previous = {"question": "还有别的办法吗？", "reply": "可以换个日期吗？"}
        text = "这两块可以分开看。\n" + "不妨换个角度。"*150 + "这次你更在意什么呢？"
        model = Mock(return_value=text)
        data = self.dialogue(context=[previous], question="可以！🙂 AA 那笔呢？")
        result = service.analyze(data, model)
        self.assertEqual(result["reply"], text)
        messages = model.call_args.args[0]
        self.assertEqual(messages[1:], [
            {"role": "user", "content": previous["question"]},
            {"role": "assistant", "content": previous["reply"]},
            {"role": "user", "content": data["question"]},
        ])
        prompt = messages[0]["content"]
        self.assertIn("1440.00", prompt)
        self.assertIn("周末", prompt)
        for directive in ("只谈", "只讲", "只评价", "两句话", "不用反问", "JSON", "不复述金额"):
            self.assertNotIn(directive, prompt)
        model.assert_called_once()

    def test_free_dialogue_exact_arithmetic_is_optional_and_bound_to_ledger(self):
        text = "还差 {{goal-(delivery_mean-canteen_mean)*5}} 元。占比 {{delivery/total*100}}%。"
        data = self.dialogue(context=[], constraints={"goal": 10000})
        result = service.analyze(data, Mock(return_value=text))
        self.assertEqual(result["reply"], "还差 40 元。占比 33.33%。")
        for expr in ("missing", "1/0", "1**100", "open()", "a.b", "1+"):
            quoted = "保留这段原话 {{" + expr + "}}。合计{{total}}元。"
            answer = service.analyze(self.dialogue(context=[]), Mock(return_value=quoted))
            self.assertEqual(answer["reply"], quoted.replace("{{total}}", "1440"))

    def test_combined_actions_and_missing_cost(self):
        values = service.dialogue_values(self.dialogue(context=[]))
        def trial(*changes):
            call = {"name": "simulate_spending", "arguments": json.dumps({"changes": changes, "goal": 100})}
            return service.execute(call, values, service.calculate, service.decimal_amount)
        swap = dict(category="delivery", replace=5, with_category="canteen")
        result = trial(swap)
        self.assertEqual(result["saved"], "60.00")
        self.assertEqual(result["items"][0]["remaining"], 15)
        self.assertEqual(result["gap"], "40.00")
        self.assertEqual(result["new_total_count"], 37)
        ten = trial(dict(swap, replace=10))
        self.assertEqual(ten["counts_after"], {"delivery": {"before": 20, "after": 10},
                                              "canteen": {"before": 10, "after": 20}})
        self.assertEqual(ten["items"][0]["original_replaced_cost"], "240.00")
        self.assertEqual(ten["items"][0]["replacement_cost"], "120.00")
        self.assertEqual(trial(swap, dict(category="canteen", remove=1))["counts_after"]["canteen"]["after"], 14)
        self.assertEqual(result["items"][0]["minimum_for_goal"], {"replace": 9, "saved": "108.00"})
        self.assertEqual(trial(dict(swap, replace=3))["items"][0]["swap"]["net"], "3 × 12.00 = 36.00")
        self.assertEqual(trial(dict(swap, unit_price=22), dict(category="tea", remove=2))["saved"], "120.00")
        self.assertIn("error", trial(swap, dict(category="food", budget=400)))
        self.assertIn("error", trial(dict(category="delivery", replace=5)))
        self.assertIn("error", trial(dict(swap, replace=21)))
        self.assertNotIn("{{", service.calculate("{{total-goal}}", values))

    def spending(self, changes, **options):
        values = service.dialogue_values(self.dialogue(context=[]))
        call = {"name": "simulate_spending", "arguments": json.dumps(dict(changes=changes, **options))}
        return service.execute(call, values, service.calculate, service.decimal_amount)

    def test_nonrecurring_is_not_saving_and_unchanged_items_count(self):
        swap = dict(category="delivery", replace=6, with_category="canteen")
        half = dict(category="tea", halve=True)
        excluded = dict(category="shopping", exclude=420)
        trial = self.spending([swap, half, excluded], goal=100, max_replace=6)
        self.assertEqual(trial.get("baseline"), "1020.00", trial)
        self.assertEqual((trial["saved"], trial["target_budget"], trial["new_total"]), ("102.00", "920.00", "918.00"))
        self.assertEqual(trial["counts_after"]["tea"]["after"], 2)
        self.assertEqual(trial["projected"], dict(living="300.00", delivery="336.00", canteen="192.00",
                                                 tea="30.00", dinner="60.00", shopping="0.00"))
        self.assertIn("300.00", str(service.tool_feedback(trial, service.LEDGER_LABELS)))
        five = self.spending([dict(swap, replace=5), half, excluded], goal=100)
        self.assertEqual((five["saved"], five["gap"]), ("90.00", "10.00"))
        self.assertEqual(five["combined_minimum"], {"replace": 6, "saved": "102.00"})
        self.assertNotIn("combined_minimum", self.spending([swap, half, excluded], goal=150, max_replace=6))
        feedback = service.tool_feedback(trial, service.LEDGER_LABELS)
        self.assertIn("50.00%", feedback["奶茶取消笔数"])
        self.assertNotIn("420", str(feedback["各类支出变化（元）"]))
        self.assertEqual(self.spending([dict(category="tea", remove=3)])["saved"], "45.00")
        for invalid in (dict(half, remove=3), dict(category="living", exclude=301),
                        dict(category="dinner", halve=True), dict(excluded, budget=0)):
            self.assertIn("error", self.spending([invalid]))
        other = self.spending([dict(category="living", exclude=120), dict(category="delivery", halve=True)])
        self.assertEqual((other["baseline"], other["saved"], other["new_total"]), ("1320.00", "240.00", "1080.00"))

    def test_final_budget_includes_transfers_in_either_order(self):
        swap = dict(category="delivery", replace=5, with_category="canteen")
        budget = dict(category="canteen", budget=180, source="user")
        for changes in ([swap, budget], [budget, swap]):
            trial = self.spending(changes, goal=100)
            self.assertEqual((trial["saved"], trial["new_total"], trial["gap"]), ("60.00", "1380.00", "40.00"))
            summary = service.tool_feedback(trial, service.LEDGER_LABELS)
            self.assertEqual(summary["食堂用户提供"], {"最终预算": "180.00"})
            self.assertEqual(trial["balances"]["delivery"]["change"], "-120.00")
            self.assertEqual(trial["balances"]["canteen"]["change"], "60.00")
        self.assertIn("error", self.spending([swap, dict(budget, budget=50)]))
        self.assertIn("error", self.spending([dict(swap, with_category="food")]))
        self.assertIn("error", self.spending([dict(swap, with_category="unknown", replacement_price=3)]))

    def test_independent_combinations_and_limit(self):
        swap = dict(category="delivery", replace=5, with_category="canteen")
        trial = self.spending([swap], goal=100, max_replace=5, alternatives=[
            [dict(swap, replace=9)], [swap, dict(category="living", budget=260)],
            [dict(category="delivery", replace=5, replacement_price=15)]])
        first, invalid, combined, estimate = trial["scenarios"]
        self.assertNotIn("minimum_for_goal", first["items"][0])
        self.assertEqual(first["items"][0]["maximum_possible_saving"], "60.00")
        self.assertIn("error", invalid)
        self.assertTrue(combined["reached"])
        self.assertEqual(combined["new_total"], "1340.00")
        self.assertEqual(estimate["saved"], "45.00")
        feedback = service.tool_feedback(trial, service.LEDGER_LABELS)
        self.assertIn("外卖假设", feedback["独立试算4"])
        self.assertIn("减少120.00", feedback["独立试算1"]["各类支出变化（元）"][0])
        self.assertIn("增加60.00", feedback["独立试算1"]["各类支出变化（元）"][1])
        phone = self.spending([dict(swap, replace=15), dict(category="tea", remove=2)], goal=300)
        self.assertEqual((phone["saved"], phone["gap"]), ("210.00", "90.00"))

    def test_flat_alternatives_do_not_corrupt_main_trial(self):
        swap = dict(category="delivery", replace=5, with_category="canteen")
        trial = self.spending([swap], goal=100, alternatives=[swap, dict(category="living", budget=260)])
        main, *invalid = trial["scenarios"]
        self.assertEqual(main["gap"], "40.00")
        self.assertEqual(len(invalid), 2)
        for item in invalid:
            self.assertIn("按方案分组", item["error"])
            self.assertNotIn("saved", item)

    def test_ledger_hierarchy_and_unlisted_food(self):
        data = self.dialogue(context=[])
        data["metrics"].pop()
        prompt = service.dialogue_prompt(data, None)
        self.assertIn("占餐饮金额66.67%，占餐饮笔数57.14%", prompt)
        self.assertIn("其余餐饮：合计60.00元，1笔", prompt)
        self.assertIn("合计 1440.00 元，共 37 笔", prompt)
        self.assertIn("食堂的2.00倍", prompt)

    def test_phone_tool_inputs_and_source_metadata(self):
        exclude = dict(category="shopping", exclude=420, source="user")
        swap = dict(category="delivery", replace=6, with_category="canteen")
        half = dict(category="tea", halve=True, source="user")
        first = self.spending([exclude], goal=100, max_replace=20,
                              alternatives=[[dict(swap, replace=9)]])
        self.assertEqual(first["scenarios"][0]["baseline"], "1020.00")
        self.assertEqual(first["scenarios"][0]["saved"], "0.00")
        trial = self.spending([exclude, half, swap], goal=100, max_replace=6, alternatives=[])
        self.assertEqual((trial["new_total"], trial["saved"]), ("918.00", "102.00"))
        for item in (dict(exclude, source="unknown"), dict(exclude, remove=1),
                     dict(exclude, budget=0), dict(half, remove=2)):
            self.assertIn("error", self.spending([item]))

    def _stream(self, parts, finish="stop"):
        rows = [{"choices": [{"delta": part if isinstance(part, dict) else {"content": part}}]}
                for part in parts]
        rows.append({"choices": [{"delta": {}, "finish_reason": finish}]})
        rows.append({"choices": [], "usage": {"prompt_tokens": 100, "completion_tokens": 42}})
        response = io.BytesIO(b"".join(b"data: " + json.dumps(row).encode() + b"\n" for row in rows)
                              + b"data: [DONE]\n")
        response.status = 200
        return response

    def test_protocol_markers_split_in_content_and_ordinary_prose(self):
        prose = "可按 A < B 算。**DSML** 和 tool_calls 是什么？<b>不改</b> 🙂"
        for bars in ("｜｜", "||", "∣∣", "｜", "| | "):
            markup = (f"<{bars}DSML{bars}tool_calls><{bars}DSML{bars}invoke name=\"calculate\">"
                      f"private</{bars}DSML{bars}invoke></{bars}DSML{bars}tool_calls>")
            for chunks in ([prose + markup + "接着说"], list(prose + markup + "接着说")):
                parts = []
                msg, _, _ = service.read_stream(self._stream(chunks), parts.append, float("inf"))
                self.assertEqual("".join(parts), prose + "接着说")
                self.assertEqual(msg["content"], "".join(parts))
        parts = []
        msg, _, _ = service.read_stream(self._stream(["第一句", "<｜｜D", "SML｜｜invoke", "private"]),
                                        parts.append, float("inf"))
        self.assertEqual(parts, ["第一句"])
        self.assertEqual(msg["content"], "第一句")

    def test_invalid_markup_recovery_never_executes_prose(self):
        data = self.dialogue(context=[{"question": "前一问", "reply": "<｜｜DSML｜｜tool_calls>private"}],
                             constraints={}, question="要换几次？")
        fake = '<｜｜DSML｜｜tool_calls><｜｜DSML｜｜invoke name="simulate_spending">private'
        native = {"tool_calls": [{"index": 0, "id": "ok", "function": {
            "name": "simulate_spending", "arguments": json.dumps({"changes": [
                {"category": "shopping", "exclude": 420, "source": "user"},
                {"category": "tea", "halve": True},
                {"category": "delivery", "replace": 6, "with_category": "canteen"}], "goal": 100})}}]}
        budget = Mock(team=True)
        messages = service.dialogue_messages(data, "系统")
        with patch.object(service, "build_opener") as opener, patch.object(
                service, "execute", wraps=service.execute) as run:
            send = opener.return_value.open
            send.side_effect = [self._stream(list(fake)), self._stream([native], "tool_calls"),
                                self._stream(["换六次，", "共省 102 元。"])]
            parts = []
            result = service.provider((*CONFIG, "test"), messages, budget=budget, dialogue=True,
                                      values=service.dialogue_values(data), emit=parts.append)
            self.assertEqual(result, "换六次，共省 102 元。")
            self.assertEqual(parts, ["换六次，", "共省 102 元。"])
            run.assert_called_once()
            self.assertEqual(budget.settle.call_count, 3)
            calls = [json.loads(c.args[0].data) for c in send.call_args_list]
            for req in calls:
                self.assertNotIn("private", str(req))
                self.assertIn("前一问", str(req))
                self.assertIn(data["question"], str(req))
            self.assertIn("918.00", calls[-1]["messages"][-1]["content"])
            self.assertNotIn("tools", calls[-1])

    def test_corrupt_tool_prose_has_bounded_failure_and_no_tool_execution(self):
        with patch.object(service, "build_opener") as opener, patch.object(service, "execute") as run:
            send = opener.return_value.open
            send.side_effect = lambda *a, **kw: self._stream(["<||DSML||tool_calls>private"])
            parts = []
            budget = Mock(team=True)
            with self.assertRaises(ValueError):
                service.provider((*CONFIG, "test"), [{"role": "system", "content": "系统"}],
                                 budget=budget, dialogue=True, values={}, emit=parts.append)
            self.assertLessEqual(send.call_count, 3)
            self.assertEqual(send.call_count, budget.settle.call_count)
            run.assert_not_called()
            self.assertFalse(parts)

    def test_bad_argument_then_valid_native_call_and_final_text(self):
        data = self.dialogue(context=[], constraints={})
        def call(n):
            change = dict(category="delivery", replace=n, with_category="canteen")
            body = json.dumps(dict(changes=[change], max_replace=6))
            return {"tool_calls": [{"index": 0, "id": str(n), "function": {
                "name": "simulate_spending", "arguments": body}}]}

        with patch.object(service, "build_opener") as opener:
            send = opener.return_value.open
            send.side_effect = [self._stream([call(7)], "tool_calls"),
                                self._stream(["<｜｜DSML｜｜tool_calls>private", call(6)], "tool_calls"),
                                self._stream(["换六次，净省 72 元。"])]
            parts = []
            result = service.provider((*CONFIG, "test"), service.dialogue_messages(data, "系统"),
                                      budget=Mock(team=True), dialogue=True,
                                      values=service.dialogue_values(data), emit=parts.append)
            self.assertEqual(parts, [result])
            self.assertEqual(result, "换六次，净省 72 元。")
            calls = [json.loads(c.args[0].data) for c in send.call_args_list]
            self.assertIn("error", calls[1]["messages"][-1]["content"])
            self.assertIn("72.00", calls[2]["messages"][-1]["content"])
            self.assertNotIn("private", str(calls[2]))
            self.assertNotIn("tools", calls[2])

    def test_fragmented_tool_and_private_reasoning(self):
        deltas = [{"reasoning_content": "private"},
                  {"tool_calls": [{"index": 0, "id": "abc", "function": {"name": "calculate", "arguments": "{"}}]},
                  {"tool_calls": [{"index": 0, "function": {"arguments": "}"}}]}]
        lines = [json.dumps({"choices": [{"delta": d, "finish_reason": None}]}) for d in deltas]
        lines.append(json.dumps({"choices": [{"delta": {}, "finish_reason": "tool_calls"}]}))
        lines.append(json.dumps({"choices": [], "usage": {"completion_tokens": 42}}))
        raw = "".join("data: " + line + chr(10) for line in lines + ["[DONE]"])
        emit = Mock()
        message, finish, usage = service.read_stream(io.BytesIO(raw.encode()), emit, float("inf"))
        self.assertEqual(finish, "tool_calls")
        self.assertEqual(message["tool_calls"][0]["function"]["arguments"], "{}")
        self.assertEqual(usage["completion_tokens"], 42)
        emit.assert_not_called()
        with self.assertRaises(ValueError):
            service.read_stream(io.BytesIO(b""), emit, float("inf"))

    def test_dialogue_carries_authorized_text_verbatim(self):
        turn = {"question": "水电、话费呢？", "reply": "总计1440.00元，有银行卡活动吗？"}
        model = Mock(return_value="本月共{{count}}笔。")
        result = service.analyze(self.dialogue(context=[turn], question="1340.00元可以吗？",
                                               constraints={}, incomplete=True), model)
        messages = model.call_args.args[0]
        self.assertEqual([m["content"] for m in messages[1:]],
                         [turn["question"], turn["reply"], "1340.00元可以吗？"])
        self.assertIn("不完整", messages[0]["content"])
        self.assertEqual(result["reply"], "本月共37笔。")

    def test_dialogue_history_excludes_injected_roles_and_details(self):
        for turn in (
                     {"question":"可以吗","reply":"可以","rows":[]},
                     {"role":"system","content":"test"}):
            model = Mock()
            with self.assertRaises(ValueError):
                service.analyze(self.dialogue(context=[turn]), model)
            model.assert_not_called()

    def test_dialogue_model_selects_evidence_but_cannot_supply_totals(self):
        reply = {"comment": "不必硬省。", "evidence": ["canteen", "canteen", "invented"]}
        data = self.dialogue()
        parts = service.dialogue_result(reply, data)["parts"]
        self.assertEqual(parts[0]["refs"], ["canteen"])
        self.assertEqual(len(parts), 1)
        data["constraints"] = {}
        self.assertEqual(service.dialogue_result(reply, data)["parts"], parts)

    def test_dialogue_references_use_only_current_metrics(self):
        for voice in ("friendly", "calm"):
            data = self.dialogue(voice=voice, constraints={}, metrics=[
                {"code": "living", "count": 1, "amount": 30000},
                {"code": "shopping", "count": 1, "amount": 42000},
            ])
            model = Mock(return_value=json.dumps({"parts": [
                {"text": "[living.sum]。", "refs": ["[living.sum]", "shopping.sum"]},
            ]}))
            result = service.analyze(data, model)
            model.assert_called_once()
            system = model.call_args.args[0][0]["content"]
            self.assertIn("本轮可用的类别代码只有 living、shopping。", system)
            self.assertNotIn(data["question"], system)
            self.assertEqual(result["parts"][0]["refs"], ["[living.sum]", "shopping.sum"])

    def test_followup_uses_phone_totals_without_inline_figures(self):
        data = self.dialogue(question="那按照我前面说的这些情况，你觉得还有什么值得省的地方吗？")
        data["constraints"].pop("exceptions")
        analysis = {"text": "食堂是日常吃饭，聚餐也未必多余，没必要硬省。", "depends": [0]}
        model = Mock(return_value=json.dumps({"parts": [{"stat": "remaining"}, analysis]}))
        result = service.analyze(data, model)
        model.assert_called_once()
        prompt = model.call_args.args[0][0]["content"]
        self.assertIn('{"stat":"remaining"}', prompt)
        self.assertNotIn("swap.5", prompt)
        self.assertNotIn("discount.100", prompt)
        self.assertEqual(result["parts"], [{"text": "[remaining]。"}, analysis])

    def test_invalid_stat_cannot_turn_into_a_valid_dependency(self):
        for bad in ("other.sum", "remaining]。[total", ["total"], "remaining.sum"):
            data = self.dialogue()
            parts = [{"stat": bad}, {"text": "依赖错误金额", "depends": [0]},
                     {"stat": "total", "text": "金额错误"}, {"stat": "food.sum", "depends": [0]},
                     {"text": "不用再比价。"}]
            model = Mock(return_value=json.dumps({"parts": parts}))
            result = service.analyze(data, model)
            self.assertEqual(result["parts"], [
                {}, parts[1], {}, {"text": "[food.sum]。", "depends": [0]}, parts[4],
            ])

    def test_dialogue_preserves_indices_and_user_voice(self):
        core_style = Mock(side_effect=AssertionError("must not override calm voice"))
        model = Mock(return_value=json.dumps({"parts": [None, {"text": "不用再比价。"},
                                                        {"text": "继续保留", "depends": [1]}],
                                             "changes": [{"kind": "reject", "quote": "不想比价",
                                                          "key": "price", "extra": "private-marker"}]}))
        result = service.analyze(self.dialogue(voice="calm"), model, core_style)
        core_style.assert_not_called()
        self.assertEqual(result["parts"][0], {})
        self.assertEqual(result["parts"][2]["depends"], [1])
        self.assertNotIn("private-marker", str(result))
        self.assertIn("不要调侃", model.call_args.args[0][0]["content"])

    def test_dialogue_preserves_action_scope_even_for_a_short_comment(self):
        data = self.dialogue(constraints={"protected": {"shopping": "some"}})
        part = {"comment": "可先考虑其余非必需购物。", "affects": ["shopping"],
                "conditional": True, "requires": ["check_need"]}
        model = Mock(return_value=json.dumps(part))
        result = service.analyze(data, model)
        self.assertIn("conditional", model.call_args.args[0][0]["content"])
        self.assertEqual(result["parts"], [{"text": part.pop("comment"), **part}])
        model.assert_called_once()

    def test_dialogue_limits_fields_before_model(self):
        for update in ({"history": ["旧问题"]}, {"rows": []}, {"question": "我的学号是123 456"},
                       {"constraints": {"protected": {"shopping": "id-123"}}},
                       {"constraints": {"protected": {"other": "all"}}},
                       {"constraints": {"asked": "私人备注"}},
                       {"constraints": {"exceptions": {"track": "周末"}}},
                       {"constraints": {"keep": ["私人项目"]}},
                       {"constraints": {"rejected": ["private-marker"]}},
                       {"constraints": {"facts": [{"id": "private-marker"}]}},
                       {"metrics": [{"code": "food", "count": 1, "amount": 10},
                                    {"code": "dinner", "count": 1, "amount": 12}]}):
            model = Mock()
            with self.assertRaises(ValueError):
                service.analyze(self.dialogue(**update), model)
            model.assert_not_called()

    def test_dialogue_no_retry_or_diagnostic_leak(self):
        for raw, code in (("private-marker", "model_format"),
                          ('{"parts":[]}', "dialogue_structure"),
                          ('{"text":"private-marker"}', "dialogue_structure")):
            model = Mock(return_value=raw)
            with self.assertRaisesRegex(service._AnalysisFailure, "^" + code + "$"):
                service.analyze(self.dialogue(), model)
            model.assert_called_once()

    def test_guided_judgment_is_preserved_but_figures_stay_local(self):
        data = dict(format="guided", constraints={}, metrics=[
            dict(code="delivery", amount=48000, count=20),
            dict(code="canteen", amount=12000, count=10)])
        parts = dict(answer="我觉得外卖点得太多了。", reason="赶时间另说，顺路也点就不太划算。",
                     step="挑不忙的午餐去食堂。", ask="这两块开销里，你更在意哪项？",
                     facts=["delivery.sum", "delivery.mean", "canteen.mean"], swaps=5, idea="meal")
        answer = dict(action="review", goal=None, limit=None, protect=[], method="auto", focus="外卖")

        def render(changes=None, **constraints):
            return service.consultation_result({**answer, "comment": {**parts, **(changes or {})}},
                                               {**data, "constraints": constraints}, "gentle")

        result = render()
        self.assertTrue(result["comment"].startswith(parts["answer"]))
        self.assertIn("[delivery.sum]", result["comment"])
        self.assertIn("[swap.5]", result["comment"])
        self.assertNotIn("delivery.mean", result["comment"])
        self.assertEqual(result["idea"], "meal")
        self.assertEqual(render({"ask": "你要省两块钱吗？"})["comment"].splitlines()[0], parts["answer"])
        for invalid in ("省下999元", "同样的钱能吃得更饱。", "每单价格有高有低。"):
            cleaned = render({"reason": invalid})["comment"]
            self.assertTrue(cleaned.startswith(parts["answer"]))
            self.assertNotIn(invalid, cleaned)
            self.assertIn("[swap.5]", cleaned)
        self.assertEqual(service._normalize_units("最不划算的一块。"), "最不划算的一项。")
        for changes in ({"facts": ["unknown"]}, {"swaps": 21}, {"swaps": True},
                        {"answer": "这次会省八百元。"}, {"idea": "private-marker"}):
            with self.assertRaises(ValueError):
                render(changes)
        for limits in ({"limit": 3}, {"keep": ["外卖"]}, {"rejected": ["meal"]}):
            with self.assertRaises(ValueError):
                render(**limits)
        self.assertTrue(service._grounded_text("我觉得这两块偏多了。[delivery.sum]。", data, "review")
                        .startswith("我觉得这两项偏多了"))

    def test_guided_preserves_choices_and_does_not_defer_bills(self):
        data = dict(format="guided", question="不想降低生活质量，有什么省钱办法？",
                    constraints={"keepQuality": True}, metrics=[
                        dict(code="shopping", amount=42000, count=1),
                        dict(code="living", amount=30000, count=1)])
        parts = dict(answer="把购物那笔先放一放。", reason="日常生活占了大头；而购物单笔金额也高。",
                     step="不急用的先记下来。", ask="", facts=["shopping.sum"], swaps=0, idea="pause")
        text = service._advice_text(parts, data, "review", [])
        self.assertIn("下次不急着买的东西", text)
        self.assertNotIn("占了大头", text)
        self.assertIn("购物单笔金额也高", text)
        for change in ({"facts": ["living.sum"]}, {"idea": "portion"}, {"idea": "meal"}):
            with self.assertRaises(ValueError):
                service._advice_text({**parts, **change}, data, "review", [])
        with self.assertRaises(ValueError):
            service._advice_text(parts, data, "review", ["购物消费"])

    def test_rejecting_canteen_is_not_a_request_to_swap_meals(self):
        data = dict(format="guided", voice="friendly",
                    question="主要是图方便，我平时比较忙，不太想去食堂，而且我也不想戒奶茶，你还有什么别的省钱建议吗？",
                    constraints=dict(lastIdea="meal", keepQuality=True, keep=["奶茶"], rejected=["meal"]),
                    metrics=[dict(code="delivery", amount=48000, count=20),
                             dict(code="living", amount=30000, count=1)])
        prompt, _ = service.grounded_prompt(data, None)
        self.assertIn("已排除换餐", prompt)
        self.assertIn("奶茶保留", prompt)
        self.assertIn("实付价", prompt)
        self.assertTrue(service._preserve_experience(data))
        self.assertFalse(service._preserve_experience({**data, "question": "想省100元，有别的办法吗？"}))
        parts = dict(answer="看看同一份餐的实付价。", reason="不用去食堂，也不用戒奶茶。",
                     step="把包装和配送费都算进去。", ask="", facts=["delivery.sum"], swaps=0, idea="price")
        self.assertIn("[delivery.sum]", service._advice_text(parts, data, "review", []))
        for changes in (dict(idea="meal"), dict(idea="pause", facts=["living.sum"])):
            with self.assertRaises(ValueError):
                service._advice_text({**parts, **changes}, data, "review", [])

    def test_guided_continuation_accepts_only_disclosed_choices(self):
        data = payload(type="consult", format="guided", question="还有别的办法吗？",
                       constraints={"lastIdea": "price", "rejected": ["price"], "keepQuality": True},
                       metrics=[dict(code="food", amount=72000, count=35)])
        del data["intent"]
        service.validate(data)
        for change in ({"lastIdea": "原文"}, {"keepQuality": 1}, {"rejected": ["旧对话"]}):
            with self.assertRaises(ValueError):
                service.validate({**data, "constraints": change})

    def test_guided_rejects_disguised_actions_in_every_field(self):
        data = dict(format="guided", voice="friendly", question="购物不能动，外卖也不能动，还有其他省钱办法吗？",
                    constraints=dict(keep=["外卖", "购物消费", "奶茶"], keepQuality=True,
                                     rejected=["meal", "price", "pause"]),
                    metrics=[dict(code="delivery", amount=48000, count=20),
                             dict(code="shopping", amount=42000, count=1),
                             dict(code="living", amount=30000, count=1)])
        prompt, _ = service.grounded_prompt(data, None)
        for stale in ("拒绝换餐不等于", "只比较同一份", "可用 price", "若选 pause"):
            self.assertNotIn(stale, prompt)
        self.assertIn("保留外卖", prompt)
        parts = dict(answer="先看看其他开支。", reason="仅凭汇总不能判断用途。",
                     step="看看是否有固定缴费。", ask="", facts=["living.sum"], swaps=0, idea="other")
        response = dict(action="review", focus="all", goal=None, limit=None, protect=[], method="auto")
        for idea in ("track", "other"):
            for field in ("answer", "reason", "step", "ask"):
                with self.subTest(idea=idea, field=field), self.assertRaises(ValueError):
                    service.consultation_result(dict(response, comment={**parts, "idea": idea,
                        field: "记录每笔外卖实付价，下次对比选低价。"}), data, "plain")
        data["constraints"]["rejected"].append("track")
        for text in ("同店套餐哪个实付更低就选哪个", "每单记下金额", "把日常生活费先推迟",
                     "购物不是日常必需", "外卖换成小份套餐", "不用比价，但要记录每笔价格"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                service.consultation_result(dict(response, action="clarify", comment=text), data, "plain")
        ok = "不用比价，也不需要额外记账。日常生活支出主要花在哪里？"
        result = service.consultation_result(dict(response, action="clarify", comment=ok), data, "plain")
        self.assertEqual(result["comment"], ok)

    def test_necessary_scope_is_a_closed_enum_without_transaction_data(self):
        data = payload(type="consult", format="guided", question="还有哪些开支可以调整？",
                       constraints={"necessaryShopping": "all"},
                       metrics=[dict(code="shopping", amount=42000, count=1)])
        del data["intent"]
        service.validate(data)
        self.assertIn("现有购物均属必要支出", service._question_guidance(data))
        for invalid in ("学习资料", ["id"], 42000, None):
            with self.assertRaises(ValueError):
                service.validate(dict(data, constraints={"necessaryShopping": invalid}))
        with self.assertRaises(ValueError):
            service.validate(dict(data, constraints={"essentialIds": ["private-marker"]}))
        for scope in ("some", "all"):
            data["constraints"] = {"necessaryShopping": scope}
            for idea in ("pause", "other"):
                parts = dict(answer="把那笔购物推迟。", reason="先看购物。", step="晚点买。",
                             ask="", facts=["shopping.sum"], swaps=0, idea=idea)
                with self.assertRaises(ValueError):
                    service._advice_text(parts, data, "review", [])

    @patch.dict(os.environ, ENV)
    @patch.object(service, "provider")
    def test_consult_error_codes_are_correlated_and_redacted(self, provider):
        for error, raw in (("upstream", RuntimeError("private-marker")),
                           ("model_format", "private-marker"),
                           ("consult_validation", '{"comment":"private-marker"}')):
            h = self.handler()
            data = payload(type="consult", format="guided", question="还有别的办法吗？",
                           constraints={}, metrics=[dict(code="shopping", amount=42000, count=1)])
            del data["intent"]
            body = json.dumps(data).encode()
            h.headers.replace_header("Content-Length", str(len(body)))
            h.rfile = io.BytesIO(body)
            provider.side_effect = raw if isinstance(raw, Exception) else None
            provider.return_value = raw
            service.handle(h, lambda: CONFIG)
            h.send_response_only.assert_called_once_with(502)
            self.assertEqual(json.loads(h.wfile.getvalue()), {"error": error, "request_id": data["request_id"]})

    def test_citations_expand_with_a_single_subject(self):
        self.assertEqual(service._separate_facts("比如外卖平均每笔[delivery.mean]，合计[delivery.sum]。"),
                         "比如[delivery.mean]，[delivery.sum]。")
        self.assertEqual(service._separate_facts("食堂和奶茶也各有[tea.sum]。"), "[tea.sum]。")
        self.assertEqual(service._separate_facts("食堂方便时可以少点外卖。[canteen.mean]。"),
                         "食堂方便时可以少点外卖。[canteen.mean]。")

    def test_only_standalone_evidence_survives_unverified_numbers(self):
        data = {"format": "grounded", "metrics": [{"code": "delivery"}]}
        answer = dict(action="review", focus="外卖", goal=None, limit=None, protect=[], method="auto")

        def clean(text):
            return service.consultation_result({**answer, "comment": text}, data, "gentle")["comment"]

        safe = "优先看外卖的累计开销，[delivery.sum]。"
        self.assertEqual(clean(safe + "每餐便宜十元。这样肯定能省够。"), safe)
        passage = "优先调整外卖，点餐频率容易忽略。[delivery.sum]。"
        self.assertEqual(clean(passage + "每餐便宜十元。这样肯定能省够。"), passage)
        self.assertEqual(clean("每餐便宜十元。因此你得少点外卖，[delivery.sum]。"), "")
        self.assertEqual(clean("少花两块钱，[delivery.mean]。"), "")
        self.assertEqual(clean("先看看这一块开销，[delivery.sum]。"), "先看看这部分开销，[delivery.sum]。")
        self.assertEqual(clean("这次不需要账单依据。"), "")

    def test_grounded_review_uses_only_current_facts_and_public_style(self):
        def query(voice="friendly"):
            data = payload(type="consult", format="grounded", question="为什么总觉得没花多少？",
                           voice=voice, constraints={"pendingPrice": True},
                           metrics=[{"code": "food", "amount": 72000, "count": 35}])
            del data["intent"]
            return data

        reply = dict(action="review", focus="all", goal=None, limit=None, protect=[],
                     method="auto", comment="单次不显眼，累积起来就多了。[food.sum]。\n每周看看总数试试？")
        model = Mock(return_value=json.dumps(reply))
        state = MindState("unused")
        state.last_ego = {"private-marker": "private-marker"}
        state.psi.update(A=.1, E=.9, O=.9)
        snapshot = Mock(side_effect=lambda: core.expression_snapshot(state, style_params))
        expression = service.ExpressionSource(snapshot)
        first = service.analyze(query(), model, expression)
        self.assertEqual(first["comment"], reply["comment"])
        by_code = service.consultation_result({**reply, "focus": "food"}, query(), None)
        self.assertEqual(by_code["focus"], "餐饮美食")
        with self.assertRaises(ValueError):
            service.consultation_result({**reply, "focus": "shopping"}, query(), None)
        self.assertIn("[food.sum]", model.call_args.args[0][0]["content"].split("本轮可选引用：")[-1])
        self.assertNotIn("[shopping.sum]", model.call_args.args[0][0]["content"].split("本轮可选引用：")[-1])
        self.assertIn(service.EXPRESSION_CUES["focus"], model.call_args.args[0][0]["content"])
        self.assertIn(service.WRITING_CUES["compare"], model.call_args.args[0][0]["content"])
        self.assertIn(service.WRITING_CUES["brief"], model.call_args.args[0][0]["content"])
        state.e["sad"] = .8
        state.psi.update(O=.1)
        second = service.analyze(query(), model, expression)
        self.assertEqual(second["style"], "gentle")
        self.assertIn(service.EXPRESSION_CUES["gentle"], model.call_args.args[0][0]["content"])
        self.assertNotIn(service.WRITING_CUES["compare"], model.call_args.args[0][0]["content"])
        service.analyze(query("calm"), model, expression)
        self.assertIn("不要调侃", model.call_args.args[0][0]["content"])
        service.analyze(query("numbers"), model, expression)
        self.assertEqual(snapshot.call_count, 2)
        self.assertNotIn("private-marker", str(model.call_args_list))
        for text in ("合计999元[food]", "多花了八百元[food]", "[food][food]", "[unknown]", "已创建计划"):
            self.assertEqual(service.consultation_result({**reply, "comment": text}, query(), None)["comment"], "")
        for changes in ({"format": "other"}, {"constraints": {"priceChoice": "text"}}, {"history": []}):
            with self.assertRaises(ValueError):
                service.validate({**query(), **changes})

    def test_consult_only_current_question_and_approved_aggregates(self):
        query = payload(type="consult", question="我只能换五顿，还有办法吗？",
                        constraints={"goal": 10000, "limit": 10, "keep": ["奶茶"]},
                        metrics=[{"code": "food", "amount": 72000, "count": 35}])
        del query["intent"]
        response = dict(action="save", focus="外卖", goal=None, limit=5,
                        protect=[], method="auto", comment="可以先看看有没有能推迟的购物。")
        model = Mock(return_value=json.dumps(response))
        answer = service.analyze(query, model, lambda: "gentle")
        self.assertEqual(answer["limit"], 5)
        self.assertEqual(answer["style"], "gentle")
        sent = json.loads(model.call_args.args[0][1]["content"])
        self.assertEqual(sent, {k: v for k, v in query.items() if k not in {"version", "request_id"}})
        for changes in (dict(question="联系我13812345678"), dict(question="我的订单"),
                        dict(rows=[]), dict(history=[]), dict(constraints={"goal": -1}),
                        dict(constraints={"keep": ["私人商家"]})):
            with self.assertRaises(ValueError):
                service.validate({**query, **changes})
        for changes in (dict(limit=True), dict(goal=-10), dict(focus="张三"), dict(amount=10)):
            with self.assertRaises(ValueError):
                service.consultation_result({**response, **changes}, query, None)
        for comment in ("预计节省999元", "已创建计划", "支出偏高"):
            safe = service.consultation_result({**response, "comment": comment}, query, None)
            self.assertEqual(safe["comment"], "")
            self.assertEqual(safe["limit"], 5)

    def test_core_style_is_local_and_user_voice_wins(self):
        state = MindState("unused")
        state.last_ego = {"private-marker": "private-marker"}
        state.psi.update(A=0.1, E=0.9)
        expression = Mock(side_effect=lambda: core.expression_for(state, style_params))
        model = Mock(return_value=ANSWER)
        first = service.analyze(payload(), model, expression)
        self.assertEqual(first["style"], "focus")
        state.e["sad"] = .8
        second = service.analyze(payload(), model, expression)
        self.assertEqual(second["style"], "gentle")
        self.assertEqual(first["refs"], second["refs"])
        self.assertEqual(model.call_args_list[0], model.call_args_list[1])
        self.assertNotIn("private-marker", str(model.call_args_list))
        state.e["sad"] = 0
        state.psi["A"] = 1
        self.assertEqual(service.analyze(payload(), model, expression)["style"], "gentle")
        self.assertEqual(service.analyze(payload(voice="numbers"), model, expression)["style"], "plain")
        self.assertEqual(expression.call_count, 3)
        state.psi["A"] = float("nan")
        with self.assertRaises(ValueError):
            core.expression_for(state, style_params)

    @patch.object(core, "start_if_verified")
    def test_owner_bridge_disabled_by_default_and_reuses_core_budget(self, start):
        budget = Mock(HOST="api.deepseek.com", MODEL="deepseek-v4-pro", LIMIT=4800000)
        budget.credential.return_value = "synthetic"
        engine = SimpleNamespace(state=MindState("unused"))
        with patch.dict(os.environ, {}, clear=True):
            self.assertIsNone(core.start_for_owner(engine, style_params, budget))
            budget.credential.assert_not_called()
            os.environ["ZHIZHANG_VERIFIED"] = "1"
            budget.used.return_value = budget.LIMIT
            with self.assertRaises(ValueError):
                core.start_for_owner(engine, style_params, budget)
            start.assert_not_called()
            budget.used.return_value = 100
            core.start_for_owner(engine, style_params, budget)
            self.assertIs(start.call_args.kwargs["budget"], budget)
            self.assertEqual(start.call_args.args[0](), ("https://api.deepseek.com", "synthetic", budget.MODEL))
            self.assertEqual(start.call_args.kwargs["expression"](), "gentle")

    @patch.object(service, "build_opener")
    def test_budget_before_request_and_usage_settlement(self, opener):
        budget = Mock(HOST="model.invalid/v1", MODEL="test-model")
        approved = (*CONFIG, "test")
        events = []

        @contextlib.contextmanager
        def network():
            events.append("open")
            try:
                yield
            finally:
                events.append("close")

        budget.reserve.side_effect = ValueError()
        with self.assertRaises(ValueError):
            service.provider(approved, [], budget=budget, network_scope=network)
        self.assertEqual(events, [])
        opener.assert_not_called()
        budget.reserve.side_effect = None
        response = opener.return_value.open.return_value.__enter__.return_value
        response.status = 200
        usage = {"prompt_tokens": 20, "completion_tokens": 12}
        response.read.return_value = json.dumps({
            "usage": usage, "choices": [{"finish_reason": "stop", "message": {"content": ANSWER}}]
        }).encode()
        self.assertEqual(service.provider(approved, [], budget=budget, network_scope=network), ANSWER)
        self.assertEqual(events, ["open", "close"])
        self.assertTrue(any(isinstance(item, service.ProxyHandler) and item.proxies == {}
                            for item in opener.call_args.args))
        budget.settle.assert_called_once_with(budget.reserve.return_value, usage)
        opener.return_value.open.side_effect = TimeoutError()
        with self.assertRaises(TimeoutError):
            service.provider(approved, [], budget=budget, network_scope=network)
        self.assertEqual(events, ["open", "close"] * 2)
        self.assertEqual(opener.return_value.open.call_count, 2)
        self.assertEqual(budget.settle.call_count, 1)

    def test_stateless(self):
        model = Mock(return_value='{"refs":["M0"],"style":"plain","insight":"period"}')
        data = payload(rows=[{"category": "food", "period": 2, "band": 2}])
        result = service.analyze(data, model)
        self.assertEqual(result["version"], 4)
        with self.assertRaises(ValueError):
            service.analyze(data, model)
        model.return_value = ANSWER
        service.analyze(payload(), model)
        messages = model.call_args.args[0]
        self.assertEqual(len(messages), 2)
        self.assertNotIn("rows", messages[1]["content"])
        self.assertNotIn("request_id", messages[1]["content"])

    def test_deny_extra_fields(self):
        model = Mock()
        for data in [payload(user_id="owner"), payload(merchant="marker"), payload(topic="marker"),
                     payload(metrics=[{"id": "M0", "code": "current", "count": 3, "amount": 5, "note": "marker"}]),
                     payload(rows=[{"category": "food", "band": 1, "period": 8}]),
                     payload(type="brief", rows=[]), payload(type="query_intent", terms=["marker"], metrics=[])]:
            with self.assertRaises(ValueError):
                service.analyze(data, model)
        model.assert_not_called()

    def test_bad_output(self):
        for output in ['{"refs":["unknown"],"style":"plain"}', '{"amount":999}',
                       '{"style":"compare","refs":["M0"]}', 'not json']:
            with self.assertRaises(ValueError):
                service.analyze(payload(), lambda _: output)

    def test_query(self):
        result = service.analyze(payload(type="query_intent", terms=["贵", "对比"], metrics=[]),
                                 lambda _: '{"intent":"change"}')
        self.assertEqual(result["intent"], "change")

    def handler(self, tls=True, token="x"*40):
        handler = Mock()
        handler.path = service.PATH
        handler.connection = Mock(spec=ssl.SSLSocket) if tls else None
        handler.headers = Message()
        handler.headers["Content-Type"] = "application/json"
        handler.headers["Authorization"] = "Bearer " + token
        handler.headers["X-Zhizhang-Policy"] = POLICY
        body = json.dumps(payload()).encode()
        handler.headers["Content-Length"] = str(len(body))
        handler.rfile, handler.wfile = io.BytesIO(body), io.BytesIO()
        return handler

    @patch.dict(os.environ, ENV)
    @patch.object(service, "provider")
    def test_owner_tls_and_no_transcript(self, provider):
        for h in [self.handler(False), self.handler(token="y"*40)]:
            service.handle(h, None)
            h.send_response_only.assert_called_once_with(403)
            self.assertEqual(h.rfile.tell(), 0)
        provider.assert_not_called()
        provider.return_value = ANSWER
        h = self.handler()
        service.handle(h, lambda: CONFIG)
        h.send_response_only.assert_called_once_with(200)
        self.assertNotIn(b"33600", h.wfile.getvalue())
        provider.side_effect = RuntimeError("private-marker")
        h = self.handler()
        service.handle(h, lambda: CONFIG)
        h.send_response_only.assert_called_once_with(502)
        self.assertNotIn(b"private-marker", h.wfile.getvalue())

    @patch.dict(os.environ, ENV)
    @patch.object(service, "provider")
    def test_changed_policy_denied_before_reading_bill(self, provider):
        for field in ("ZHIZHANG_APPROVED_PROVIDER", "ZHIZHANG_APPROVED_MODEL",
                      "ZHIZHANG_RETENTION", "ZHIZHANG_VERIFIED"):
            with patch.dict(os.environ, {field: "changed"}):
                h = self.handler()
                service.handle(h, lambda: CONFIG)
                h.send_response_only.assert_called_once_with(403)
                self.assertEqual(h.rfile.tell(), 0)
        provider.assert_not_called()

    def test_grounded_explanations(self):
        first = payload()["metrics"][0]
        second = dict(first, id="M1", code="food", count=4, amount=10000)
        change = payload(intent="change", metrics=[dict(first, code="previous"), dict(second, code="current")])
        summary = payload(type="deep", intent="summary", topic="all", metrics=[first, second])
        for data, mode in [(summary, "share"), (change, "drivers")]:
            answer = dict(refs=["M0", "M1"], style="focus", insight=mode)
            self.assertEqual(service.analyze(data, lambda _: json.dumps(answer))["insight"], mode)
            for bad in [dict(answer, refs=["M0"]), dict(answer, refs=["M1","M0"]),
                        dict(answer, amount=0), dict(answer, insight="period")]:
                with self.assertRaises(ValueError):
                    service.analyze(dict(data, request_id=payload()["request_id"]),
                                    lambda _: json.dumps(bad))

    @patch.dict(os.environ, ENV)
    @patch.object(service, "provider", return_value=ANSWER)
    def test_dashboard_route_cannot_forward_to_chat(self, provider):
        # Loading the dashboard normally installs a process-wide DNS hook.
        with patch.object(socket, "getaddrinfo", socket.getaddrinfo):
            import serve
        with contextlib.ExitStack() as stack:
            hooks = [stack.enter_context(patch.object(serve, name)) for name in (
                "_chat_append", "_chat_save", "_bridge_chat", "_bridge_inject",
                "_bridge_append", "_remember_memory", "_recall_memory", "_notice_push",
                "_append_action_log", "_live_log_append", "_llm_chat", "call_plugin",
            )]
            stack.enter_context(patch.object(serve, "_llm_config", return_value=CONFIG))
            for tls, status in [(False, 403), (True, 403)]:
                h = self.handler(tls)
                serve.Handler.do_POST(h)
                h.send_response_only.assert_called_once_with(status)
                h._check_access.assert_not_called()
                h._chat_api.assert_not_called()
                h.log_message.assert_not_called()
            chat = Mock(path="/api/chat")
            chat._check_access.return_value = True
            serve.Handler.do_POST(chat)
            chat._chat_api.assert_called_once_with()
            ping = Mock(path="/api/ping")
            ping._check_access.return_value = True
            serve.Handler.do_GET(ping)
            self.assertEqual(ping._send.call_args.args[1]["service"], "console")
            for method in (serve.Handler.do_GET, serve.Handler.do_POST,
                           serve.Handler.do_PATCH, serve.Handler.do_DELETE):
                denied = Mock(path="/api/cron/jobs/test")
                denied._check_access.return_value = False
                method(denied)
                self.assertEqual(denied._send.call_args.args[0], 401)
            provider.assert_not_called()
            for hook in hooks:
                hook.assert_not_called()
