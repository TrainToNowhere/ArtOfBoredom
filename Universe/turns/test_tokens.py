import unittest

from turns.tokens import (
    Calibration,
    clip_text,
    estimate_message,
    estimate_messages,
    estimate_text,
    estimate_tools,
    human_tokens,
)


class TokenTests(unittest.TestCase):
    def test_empty(self):
        self.assertEqual(estimate_text(""), 0)

    def test_ascii_about_four_chars_per_token(self):
        self.assertEqual(estimate_text("a" * 400), 100)
        self.assertGreater(estimate_text("hello world"), 0)

    def test_non_ascii_is_not_underestimated(self):
        self.assertGreaterEqual(estimate_text("你好世界"), 4)
        self.assertGreater(estimate_text("é" * 100), estimate_text("e" * 100))

    def test_message_overhead_and_tool_calls(self):
        plain = estimate_message({"role": "user", "content": "hi"})
        toolish = estimate_message(
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "id": "x",
                        "type": "function",
                        "function": {"name": "calc", "arguments": '{"expression": "1+1"}'},
                    }
                ],
            }
        )
        self.assertGreater(plain, 0)
        self.assertGreater(toolish, plain)

    def test_tools_schema_counts(self):
        tools = [
            {
                "type": "function",
                "function": {
                    "name": "now",
                    "description": "clock",
                    "parameters": {"type": "object", "properties": {}},
                },
            }
        ]
        self.assertGreater(estimate_tools(tools), 10)
        self.assertEqual(estimate_tools(None), 0)
        self.assertEqual(estimate_tools([]), 0)

    def test_messages_sum(self):
        messages = [{"role": "user", "content": "abc"}, {"role": "assistant", "content": "def"}]
        self.assertEqual(estimate_messages(messages), sum(map(estimate_message, messages)))

    def test_clip_text(self):
        text = "word " * 5000
        clipped = clip_text(text, 100)
        self.assertLessEqual(estimate_text(clipped), 130)
        self.assertIn("truncated by runtime", clipped)
        self.assertEqual(clip_text("short", 100), "short")

    def test_human_tokens(self):
        self.assertEqual(human_tokens(0), "0")
        self.assertEqual(human_tokens(999), "999")
        self.assertEqual(human_tokens(1000), "1k")
        self.assertEqual(human_tokens(12500), "12.5k")
        self.assertEqual(human_tokens(1_500_000), "1.5M")

    def test_calibration_learns_and_clamps(self):
        calibration = Calibration()
        self.assertEqual(calibration.apply(100), 100)
        calibration.observe(100, 200)
        self.assertAlmostEqual(calibration.ratio, 2.0)
        self.assertEqual(calibration.apply(100), 200)
        calibration.observe(100, 1000)
        self.assertEqual(calibration.ratio, 3.0)  # clamped high
        calibration.observe(0, 100)
        calibration.observe(100, 0)
        self.assertEqual(calibration.samples, 2)


if __name__ == "__main__":
    unittest.main()
