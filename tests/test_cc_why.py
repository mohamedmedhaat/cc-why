import contextlib
import io
import json
import runpy
import tempfile
import time
import unittest
from collections import Counter
from pathlib import Path

from cc_why.cli import main
from cc_why.ledger import OWN_WORDS, SUMMARY, Ledger
from cc_why.rates import rate_for
from cc_why.records import ChatReader, Step, text_length

EXAMPLES = Path(__file__).parent.parent / "examples"


def step(time=0, read=0, saved_1h=0, saved_5m=0, output=0, arrived=None, **more):
    usage = {
        "output_tokens": output,
        "cache_read_input_tokens": read,
        "cache_creation": {
            "ephemeral_1h_input_tokens": saved_1h,
            "ephemeral_5m_input_tokens": saved_5m,
        },
    }
    return Step("id", time, "claude-opus-5-6", None, usage, Counter(arrived), **more)


class LedgerTest(unittest.TestCase):
    def test_cost_of_two_steps_worked_out_by_hand(self):
        """Opus 5.6: input $4, output $20, re-read $0.20 per million; a 1 h save costs 2x input."""
        costs = Ledger().add_all(
            [
                step(saved_1h=100_000, output=1_000, arrived={"start: system prompt": 10}),
                step(
                    time=60, read=100_000, saved_1h=10_000, output=500, arrived={"result: shell": 7}
                ),
            ]
        )
        self.assertAlmostEqual(costs.saved["first save of a new chat"], 0.8)
        self.assertAlmostEqual(costs.writing, 0.03)
        # 10,000 new tokens: 1,000 are Claude's own answer, 9,000 are the shell result.
        self.assertAlmostEqual(costs.saved[f"new: {OWN_WORDS}"], 0.008)
        self.assertAlmostEqual(costs.saved["new: result: shell"], 0.072)
        # The 100,000 tokens read again cost $0.02, shared by all that is in the context.
        self.assertAlmostEqual(costs.reread["start: system prompt"], 0.02 * 100 / 110)
        self.assertAlmostEqual(costs.reread["result: shell"], 0.02 * 9 / 110)
        self.assertAlmostEqual(costs.total, 0.93)

    def test_reason_for_saving_the_whole_chat_again(self):
        def reason(**second):
            first = step(saved_1h=50_000, arrived={"start: system prompt": 1})
            return list(Ledger().add_all([first, step(**second)]).resaves)

        self.assertEqual(reason(time=4_000, saved_1h=51_000), ["saved again: pause over 1 hour"])
        self.assertEqual(
            reason(time=400, saved_5m=51_000), ["saved again: pause of 5 to 60 minutes"]
        )
        self.assertEqual(
            reason(time=9, saved_1h=51_000, after_summary=True), ["saved again: after a summary"]
        )
        self.assertEqual(reason(time=9, read=50_000, saved_1h=1_000), [])

    def test_summary_replaces_everything_but_the_opening(self):
        ledger = Ledger()
        ledger.add(step(saved_1h=20_000, arrived={"start: system prompt": 1}))
        ledger.add(step(read=20_000, saved_1h=80_000, arrived={"result: shell": 1}))
        ledger.add(step(saved_1h=30_000, after_summary=True))
        self.assertEqual(ledger.context, {"start: system prompt": 20_000, SUMMARY: 10_000})

    def test_steps_before_the_period_cost_nothing_but_shape_the_context(self):
        costs = Ledger(since=100).add_all(
            [
                step(time=50, saved_1h=10_000, output=900, arrived={"pictures": 1}),
                step(time=150, read=10_000),
            ]
        )
        self.assertEqual(costs.steps, 1)
        self.assertAlmostEqual(costs.total, 0.002)
        self.assertAlmostEqual(costs.reread["pictures"], 0.002)


class RecordsTest(unittest.TestCase):
    def read(self, *records):
        return list(ChatReader(json.dumps(record) for record in records).steps())

    def answer(self, id, output, *content):
        usage = {"output_tokens": output, "input_tokens": 1}
        message = {"id": id, "model": "claude-opus-5-6", "usage": usage, "content": content}
        return {"type": "assistant", "timestamp": "2026-01-01T00:00:00Z", "message": message}

    def test_one_answer_in_several_records_counts_once(self):
        steps = self.read(self.answer("a", 5), self.answer("a", 90), self.answer("b", 7))
        self.assertEqual([s.tokens("output_tokens") for s in steps], [90, 7])

    def test_tool_result_is_charged_to_the_step_after_it(self):
        call = {"type": "tool_use", "id": "1", "name": "Bash", "input": {}}
        result = {"type": "tool_result", "tool_use_id": "1", "content": "x" * 50}
        first, second = self.read(
            {"type": "user", "message": {"content": "hello"}},
            self.answer("a", 5, call),
            {"type": "user", "message": {"content": [result]}},
            self.answer("b", 5),
        )
        self.assertEqual(first.arrived, {"your messages": 5})
        self.assertEqual(second.arrived, {"result: shell": 50})

    def test_broken_lines_are_skipped(self):
        self.assertEqual(list(ChatReader(iter(['{"type": "assis', "\n"])).steps()), [])

    def test_picture_has_a_fixed_size(self):
        self.assertEqual(text_length([{"type": "image", "source": {"data": "A" * 99_999}}]), 5_500)


class RatesTest(unittest.TestCase):
    def test_versions_of_one_model_have_their_own_price(self):
        self.assertEqual(rate_for("claude-opus-5-6", 1).input, 4)
        self.assertEqual(rate_for("claude-opus-5", 1).input, 5)
        self.assertEqual(rate_for("claude-opus-4-20250514", 1).input, 15)
        self.assertEqual(rate_for("claude-haiku-5-5", 100_000).input, 0.10)
        self.assertEqual(rate_for("claude-haiku-5-5", 100_001).input, 0.50)
        self.assertIsNone(rate_for("some-other-model", 1))


class CommandTest(unittest.TestCase):
    def test_demo_from_records_to_report(self):
        with tempfile.TemporaryDirectory() as folder:
            demo = runpy.run_path(str(EXAMPLES / "make_demo.py"))
            demo["write_demo"](Path(folder), time.time())
            text, data = self.run_command(folder), json.loads(self.run_command(folder, "--json"))
        self.assertIn("saved again: pause over 1 hour  (2x)", text)
        self.assertIn("saved again: after a summary  (1x)", text)
        self.assertEqual(data["groups"]["chats"]["steps"], 218)
        self.assertEqual(data["groups"]["helpers"]["files"], 1)
        parts = sum(group["total"] for group in data["groups"].values())
        self.assertAlmostEqual(parts, data["total"])

    def test_empty_folder(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertIn("No priced Claude Code steps", self.run_command(folder))

    def run_command(self, folder, *options):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertEqual(main(["--root", folder, *options]), 0)
        return output.getvalue()


if __name__ == "__main__":
    unittest.main()
