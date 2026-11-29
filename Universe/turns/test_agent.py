import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from turns.__main__ import _context_report, reached_done
from turns.agent import Agent
from turns.client import Response
from turns.config import ConfigError, Settings
from turns.context import ContextManager
from turns.session import Session
from turns.tools import ToolRegistry, builtin_tools


class FakeClient:
    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = []
        self.model = "fake-model"

    def chat(self, messages, tools=None, stream=False, on_delta=None, max_tokens=None, temperature=None):
        self.calls.append(
            {
                "messages": messages,
                "tools": tools,
                "stream": stream,
                "max_tokens": max_tokens,
            }
        )
        return self.replies.pop(0)


def tool_call(name="calc", arguments='{"expression": "2+2"}', call_id="c1"):
    return {
        "id": call_id,
        "type": "function",
        "function": {"name": name, "arguments": arguments},
    }


class AgentTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.workspace = root / "work"
        self.workspace.mkdir()
        self.settings = Settings(
            context_window=4096,
            reserve_output=1024,
            keep_recent=2,
            workspace=self.workspace,
            session_dir=root / "sessions",
            tool_rounds=4,
            quiet=True,
        ).finalize()
        self.registry = ToolRegistry(self.workspace)
        for tool in builtin_tools(self.workspace):
            self.registry.add(tool)
        self.session = Session.create(self.settings.session_dir, self.settings.system)

    def tearDown(self):
        self.tmp.cleanup()

    def make_agent(self, replies):
        self.client = FakeClient(replies)
        return Agent(
            self.settings,
            self.client,
            self.registry,
            self.session,
            ContextManager(self.settings),
        )

    def test_tool_call_is_executed_and_fed_back(self):
        agent = self.make_agent(
            [
                Response(content="", tool_calls=[tool_call()], finish_reason="tool_calls"),
                Response(
                    content="the answer is 4",
                    usage={"prompt_tokens": 120, "completion_tokens": 5},
                    finish_reason="stop",
                ),
            ]
        )
        answer = agent.ask("what is 2+2?")
        self.assertEqual(answer, "the answer is 4")
        self.assertEqual(len(self.client.calls), 2)

        # the second request carries the tool result
        second = self.client.calls[1]["messages"]
        self.assertEqual(second[-1]["role"], "tool")
        self.assertEqual(second[-1]["content"], "4")

        roles = [m["role"] for m in agent.conversation.messages]
        self.assertEqual(roles, ["user", "assistant", "tool", "assistant"])

        # every request carries the context report in the system prompt
        self.assertIn("Context:", self.client.calls[0]["messages"][0]["content"])

        loaded = Session.load(self.settings.session_dir, "latest")
        self.assertEqual(loaded.conversation.messages[-1]["content"], "the answer is 4")
        self.assertGreater(loaded.event_count, 0)

    def test_tool_error_is_returned_to_the_model(self):
        agent = self.make_agent(
            [
                Response(
                    tool_calls=[tool_call(arguments="{bad json")], finish_reason="tool_calls"
                ),
                Response(content="I could not calculate that.", finish_reason="stop"),
            ]
        )
        agent.ask("calculate")
        tool_message = [m for m in agent.conversation.messages if m["role"] == "tool"][0]
        self.assertIn("ERROR", tool_message["content"])

    def test_tool_round_limit(self):
        self.settings.tool_rounds = 0
        agent = self.make_agent(
            [Response(tool_calls=[tool_call()], finish_reason="tool_calls")] * 3
        )
        answer = agent.ask("loop?")
        self.assertIn("Stopped after 0 tool rounds", answer)
        tool_messages = [m for m in agent.conversation.messages if m["role"] == "tool"]
        self.assertEqual(len(tool_messages), 1)
        self.assertIn("limit reached", tool_messages[0]["content"])

    def test_reset_and_system_change_are_recorded(self):
        agent = self.make_agent([Response(content="ok", finish_reason="stop")])
        agent.ask("hi")
        agent.set_system("new system")
        agent.reset()
        self.assertEqual(agent.conversation.messages, [])
        loaded = Session.load(self.settings.session_dir, "latest")
        self.assertEqual(loaded.conversation.system, "new system")
        self.assertEqual(loaded.conversation.messages, [])

    def test_context_status_tool_shape(self):
        agent = self.make_agent([Response(content="ok", finish_reason="stop")])
        report = _context_report(agent)
        self.assertIn("fraction", report)
        self.assertIn("remaining_tokens", report)

    def test_auto_turns_must_be_positive(self):
        with self.assertRaises(ConfigError):
            Settings(
                context_window=4096,
                reserve_output=1024,
                auto_turns=0,
                workspace=Path.cwd(),
            ).finalize()


class DoneMarkerTests(unittest.TestCase):
    def test_only_a_whole_line_counts(self):
        self.assertTrue(reached_done("DONE", "DONE"))
        self.assertTrue(reached_done("```\nDONE\n```", "DONE"))
        self.assertTrue(reached_done("**done.**", "DONE"))
        self.assertFalse(reached_done("I am done with that", "DONE"))
        self.assertFalse(reached_done("DONE and more", "DONE"))

    def test_continue_prompt_follows_changed_marker(self):
        settings = Settings(
            context_window=4096,
            reserve_output=1024,
            done_marker="STOP",
            workspace=Path.cwd(),
        ).finalize()
        self.assertIn("STOP", settings.continue_prompt)

    def test_empty_env_disables_the_stop_line(self):
        with patch.dict(os.environ, {"TURNS_DONE": ""}):
            self.assertEqual(Settings.from_env().done_marker, "")

    def test_empty_marker_disables_the_check(self):
        self.assertFalse(reached_done("DONE", ""))


if __name__ == "__main__":
    unittest.main()
