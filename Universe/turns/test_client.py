import json
import unittest

from turns.client import ApiError, OpenAIClient, StreamAccumulator, TransportError, iter_sse_data
from turns.config import Settings


class EndpointTests(unittest.TestCase):
    def client(self, base):
        return OpenAIClient(Settings(base_url=base))

    def test_v1_base(self):
        client = self.client("http://127.0.0.1:8000/v1")
        self.assertEqual(client.chat_url, "http://127.0.0.1:8000/v1/chat/completions")
        self.assertEqual(client.models_url, "http://127.0.0.1:8000/v1/models")

    def test_bare_base(self):
        client = self.client("http://127.0.0.1:8000")
        self.assertEqual(client.chat_url, "http://127.0.0.1:8000/v1/chat/completions")

    def test_full_endpoint(self):
        client = self.client("https://example.test/v1/chat/completions")
        self.assertEqual(client.chat_url, "https://example.test/v1/chat/completions")
        self.assertEqual(client.models_url, "https://example.test/v1/models")

    def test_trailing_slash(self):
        client = self.client("https://openrouter.ai/api/v1/")
        self.assertEqual(client.chat_url, "https://openrouter.ai/api/v1/chat/completions")

    def test_retry_after(self):
        client = self.client("http://x/v1")
        error = ApiError(429, "slow down", "u", {"Retry-After": "2.5"})
        self.assertEqual(client._delay(0, error), 2.5)

    def test_explain(self):
        client = self.client("http://x/v1")
        self.assertIn("authentication", client.explain(ApiError(401, "no", "u")))
        self.assertIn("404", client.explain(ApiError(404, "no", "u")))
        self.assertIn("rate limited", client.explain(ApiError(429, "no", "u")))

    def test_cloud_provider_requires_an_explicit_model(self):
        client = OpenAIClient(
            Settings(provider="openrouter", base_url="https://example.test/v1")
        )
        with self.assertRaises(TransportError):
            client.resolve_model()


class SseTests(unittest.TestCase):
    def test_parses_data_lines_and_stops_at_done(self):
        lines = [
            b": keep-alive\n",
            b"\n",
            b"event: message\n",
            b'data: {"a": 1}\n',
            b'data:{"b": 2}\n',
            b"data: [DONE]\n",
            b'data: {"c": 3}\n',
        ]
        self.assertEqual(list(iter_sse_data(lines)), ['{"a": 1}', '{"b": 2}'])


class AccumulatorTests(unittest.TestCase):
    def test_content_and_tool_call_deltas(self):
        accumulator = StreamAccumulator()
        chunks = [
            {"choices": [{"delta": {"role": "assistant", "content": "Hel"}}]},
            {"choices": [{"delta": {"content": "lo"}}]},
            {
                "choices": [
                    {
                        "delta": {
                            "tool_calls": [
                                {
                                    "index": 0,
                                    "id": "call_1",
                                    "type": "function",
                                    "function": {"name": "calc", "arguments": '{"expression"'},
                                }
                            ]
                        }
                    }
                ]
            },
            {
                "choices": [
                    {
                        "delta": {
                            "tool_calls": [
                                {"index": 0, "function": {"arguments": ': "1+1"}'}}
                            ]
                        },
                        "finish_reason": "tool_calls",
                    }
                ]
            },
            {"usage": {"prompt_tokens": 100, "completion_tokens": 20}},
        ]
        deltas = [accumulator.feed(chunk) for chunk in chunks]
        self.assertEqual(deltas, ["Hel", "lo", "", "", ""])
        response = accumulator.response()
        self.assertEqual(response.content, "Hello")
        self.assertEqual(response.finish_reason, "tool_calls")
        self.assertEqual(response.usage["prompt_tokens"], 100)
        self.assertEqual(len(response.tool_calls), 1)
        self.assertEqual(response.tool_calls[0]["function"]["name"], "calc")
        self.assertEqual(response.tool_calls[0]["function"]["arguments"], '{"expression": "1+1"}')

    def test_missing_tool_id_is_filled(self):
        accumulator = StreamAccumulator()
        accumulator.feed(
            {"choices": [{"delta": {"tool_calls": [{"index": 2, "function": {"name": "now"}}]}}]}
        )
        call = accumulator.response().tool_calls[0]
        self.assertTrue(call["id"])
        self.assertEqual(call["function"]["name"], "now")


class ParseTests(unittest.TestCase):
    def test_non_stream_message_with_list_content(self):
        response = OpenAIClient._parse(
            {
                "model": "m",
                "choices": [
                    {
                        "message": {
                            "content": [{"type": "text", "text": "a"}, {"type": "text", "text": "b"}],
                            "tool_calls": [
                                {
                                    "id": "c1",
                                    "function": {
                                        "name": "calc",
                                        "arguments": {"expression": "1+1"},
                                    },
                                }
                            ],
                        },
                        "finish_reason": "stop",
                    }
                ],
            }
        )
        self.assertEqual(response.content, "ab")
        args = json.loads(response.tool_calls[0]["function"]["arguments"])
        self.assertEqual(args, {"expression": "1+1"})

    def test_empty_choices(self):
        response = OpenAIClient._parse({"model": "m"})
        self.assertEqual(response.content, "")
        self.assertEqual(response.tool_calls, [])


if __name__ == "__main__":
    unittest.main()
