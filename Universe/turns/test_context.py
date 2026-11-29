import unittest
from pathlib import Path

from turns.client import Response
from turns.context import (
    ContextManager,
    ContextStatus,
    Conversation,
    safe_cut,
)
from turns.config import Settings
from turns.tokens import estimate_messages


def make_settings(**overrides) -> Settings:
    values = dict(
        context_window=4096,
        reserve_output=1024,
        keep_recent=2,
        notify_at=0.6,
        warn_at=0.8,
        compact_at=0.9,
        workspace=Path.cwd(),
    )
    values.update(overrides)
    return Settings(**values).finalize()


def text_of(tokens: int) -> str:
    # ASCII: four characters per estimated token.
    return "x" * (tokens * 4)


def make_conversation(pairs: int, tokens: int = 1000) -> Conversation:
    conversation = Conversation(system="You are a test.")
    for _ in range(pairs):
        conversation.append({"role": "user", "content": text_of(tokens)})
        conversation.append({"role": "assistant", "content": text_of(tokens)})
    return conversation


class FakeClient:
    def __init__(self, reply: str = "- fact one\n- fact two", fail: bool = False):
        self.reply = reply
        self.fail = fail
        self.calls = []

    def chat(self, messages, tools=None, stream=False, on_delta=None, max_tokens=None, temperature=None):
        self.calls.append(messages)
        if self.fail:
            raise RuntimeError("summarizer down")
        return Response(content=self.reply)


class ConversationTests(unittest.TestCase):
    def test_rendered_puts_notice_in_system_and_summary_after(self):
        conversation = Conversation(system="base", summary="old facts")
        conversation.append({"role": "user", "content": "hi", "_meta": "private"})
        rendered = conversation.rendered("Context: 10% used")
        self.assertIn("base", rendered[0]["content"])
        self.assertIn("Context: 10% used", rendered[0]["content"])
        self.assertEqual(rendered[1]["role"], "system")
        self.assertIn("old facts", rendered[1]["content"])
        self.assertNotIn("_meta", rendered[2])
        self.assertIn("_meta", conversation.messages[0])

    def test_rendered_without_system_or_summary(self):
        conversation = Conversation(system="")
        rendered = conversation.rendered("notice")
        self.assertEqual(rendered[0]["content"], "notice")


class StatusTests(unittest.TestCase):
    def setUp(self):
        self.settings = make_settings()
        self.manager = ContextManager(self.settings)

    def status(self, fraction: float) -> ContextStatus:
        usable = self.settings.usable
        return ContextStatus(
            window=self.settings.context_window,
            usable=usable,
            used=int(usable * fraction),
            raw_used=int(usable * fraction),
            messages=1,
            has_summary=False,
            fraction=fraction,
            level=self.manager._level(fraction),
            calibration=1.0,
        )

    def test_levels_follow_watermarks(self):
        self.assertEqual(self.manager._level(0.1), "ok")
        self.assertEqual(self.manager._level(0.6), "notice")
        self.assertEqual(self.manager._level(0.8), "warn")
        self.assertEqual(self.manager._level(0.9), "critical")
        self.assertEqual(self.manager._level(1.0), "full")

    def test_notice_escalates(self):
        self.assertIn("managing the window", self.manager.notice(self.status(0.1)))
        self.assertIn("Plan your remaining steps", self.manager.notice(self.status(0.65)))
        self.assertIn("wrap up", self.manager.notice(self.status(0.85)))
        self.assertIn("compacting", self.manager.notice(self.status(0.95)))
        self.assertIn("over budget", self.manager.notice(self.status(1.1)))
        for fraction in (0.1, 0.65, 0.85, 0.95):
            self.assertIn("Context:", self.manager.notice(self.status(fraction)))

    def test_measurement_grows_with_messages_and_tools(self):
        conversation = make_conversation(1, 100)
        base, _ = self.manager.assess(conversation, None)
        with_tools, _ = self.manager.assess(
            conversation,
            [{"type": "function", "function": {"name": "x", "parameters": {}}}],
        )
        self.assertGreater(with_tools.used, base.used)

    def test_calibration_observation(self):
        conversation = Conversation(system="s")
        conversation.append({"role": "user", "content": "hello " * 100})
        rendered = conversation.rendered()
        raw = estimate_messages(rendered)
        ratio = self.manager.observe(rendered, None, {"prompt_tokens": raw * 2})
        self.assertIsNotNone(ratio)
        self.assertGreater(ratio, 1.5)


class SafeCutTests(unittest.TestCase):
    def test_small_conversation_is_untouched(self):
        self.assertEqual(safe_cut([{"role": "user", "content": "hi"}], 4), 0)

    def test_never_drops_the_last_user_turn(self):
        messages = [
            {"role": "user", "content": "one"},
            {"role": "assistant", "content": "two"},
            {"role": "user", "content": "three"},
            {"role": "assistant", "content": "four"},
        ]
        cut = safe_cut(messages, 1)
        self.assertEqual(cut, 2)
        self.assertEqual(messages[cut]["role"], "user")

    def test_does_not_orphan_tool_results(self):
        messages = [
            {"role": "user", "content": "a"},
            {"role": "assistant", "content": "", "tool_calls": [{"id": "1"}]},
            {"role": "tool", "tool_call_id": "1", "content": "r"},
            {"role": "tool", "tool_call_id": "2", "content": "r"},
            {"role": "user", "content": "b"},
        ]
        cut = safe_cut(messages, 2)
        self.assertEqual(cut, 1)
        self.assertEqual(messages[cut]["role"], "assistant")
        self.assertEqual(messages[cut + 1]["role"], "tool")

    def test_plain_boundary(self):
        messages = [
            {"role": "user", "content": "a"},
            {"role": "assistant", "content": "b"},
            {"role": "user", "content": "c"},
            {"role": "assistant", "content": "d"},
        ]
        self.assertEqual(safe_cut(messages, 2), 2)


class CompactionTests(unittest.TestCase):
    def setUp(self):
        self.settings = make_settings()
        self.manager = ContextManager(self.settings)

    def test_prepare_compacts_before_overflow(self):
        conversation = make_conversation(5, 1000)  # ~10k estimated tokens
        client = FakeClient()
        prepared = self.manager.prepare(conversation, client, None)
        self.assertTrue(prepared.events)
        self.assertEqual(prepared.events[0]["event"], "compaction")
        self.assertLess(prepared.status.fraction, self.settings.compact_at)
        self.assertIn("compacted summary", prepared.messages[1]["content"].lower())
        self.assertTrue(client.calls)
        self.assertLess(len(conversation.messages), 10)
        self.assertLessEqual(conversation.messages[-1]["role"], "user")

    def test_compaction_keeps_tool_pairing_valid(self):
        conversation = Conversation(system="s")
        for index in range(8):
            conversation.append({"role": "user", "content": text_of(500)})
            conversation.append(
                {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [
                        {
                            "id": f"call_{index}",
                            "type": "function",
                            "function": {"name": "now", "arguments": "{}"},
                        }
                    ],
                }
            )
            conversation.append({"role": "tool", "tool_call_id": f"call_{index}", "content": text_of(500)})
        self.manager.compact(conversation, FakeClient(), None, force=True)
        for index, message in enumerate(conversation.messages):
            if message.get("role") == "tool":
                self.assertGreater(index, 0)
                previous = conversation.messages[index - 1]
                self.assertIn(previous.get("role"), ("assistant", "tool"))
                if previous.get("role") == "assistant":
                    self.assertTrue(previous.get("tool_calls"))

    def test_long_tool_loop_pins_the_user_request(self):
        conversation = Conversation(system="s")
        conversation.append({"role": "user", "content": text_of(100)})
        for index in range(8):
            conversation.append(
                {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [
                        {
                            "id": f"c{index}",
                            "type": "function",
                            "function": {"name": "now", "arguments": "{}"},
                        }
                    ],
                }
            )
            conversation.append(
                {"role": "tool", "tool_call_id": f"c{index}", "content": text_of(600)}
            )
        events = self.manager.compact(conversation, FakeClient(), None, force=True)
        self.assertTrue(events)
        self.assertEqual(conversation.messages[0]["role"], "user")
        self.assertTrue(conversation.summary)
        self.assertLess(len(conversation.messages), 17)
        for index, message in enumerate(conversation.messages):
            if message.get("role") == "tool":
                self.assertGreater(index, 0)
                self.assertIn(conversation.messages[index - 1].get("role"), ("assistant", "tool"))

    def test_fallback_summary_when_the_model_fails(self):
        conversation = make_conversation(5, 1000)
        events = self.manager.compact(conversation, FakeClient(fail=True), None, force=True)
        self.assertTrue(events)
        self.assertIn("Local summary", conversation.summary)

    def test_force_on_small_conversation_does_not_truncate(self):
        conversation = Conversation(system="s")
        conversation.append({"role": "user", "content": "short question"})
        conversation.append({"role": "assistant", "content": "short answer"})
        before = [dict(message) for message in conversation.messages]
        events = self.manager.compact(conversation, FakeClient(), None, force=True)
        self.assertEqual(events, [])
        self.assertEqual(conversation.messages, before)

    def test_single_huge_message_is_truncated_as_last_resort(self):
        conversation = Conversation(system="s")
        conversation.append({"role": "user", "content": text_of(5000)})
        events = self.manager.compact(conversation, FakeClient(), None, force=True)
        self.assertTrue(events)
        self.assertEqual(events[0]["event"], "truncate")
        self.assertLess(len(conversation.messages[0]["content"]), 5000 * 4)
        self.assertIn("truncated", conversation.messages[0]["content"])

    def test_no_compaction_below_notice(self):
        conversation = Conversation(system="s")
        conversation.append({"role": "user", "content": "hi"})
        prepared = self.manager.prepare(conversation, FakeClient(), None)
        self.assertEqual(prepared.events, [])
        self.assertEqual(prepared.status.level, "ok")


if __name__ == "__main__":
    unittest.main()
