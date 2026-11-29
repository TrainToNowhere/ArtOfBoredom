import json
import os
import tempfile
import unittest
from pathlib import Path

from turns.context import Conversation
from turns.session import (
    Session,
    SessionError,
    latest_session,
    peek,
    resolve_session_path,
)


class SessionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.directory = Path(self.tmp.name) / "sessions"

    def tearDown(self):
        self.tmp.cleanup()

    def test_create_append_resume(self):
        session = Session.create(self.directory, "base prompt", model="m1")
        self.assertTrue(session.path.is_file())
        header = json.loads(session.path.read_text(encoding="utf-8").splitlines()[0])
        self.assertEqual(header["type"], "header")
        self.assertEqual(header["system"], "base prompt")
        self.assertEqual(header["model"], "m1")

        session.append({"role": "user", "content": "hello"})
        session.append({"role": "assistant", "content": "hi"})
        session.record_event("turn", usage={"total_tokens": 12})

        loaded = Session.load(self.directory, "latest")
        self.assertEqual(loaded.id, session.id)
        self.assertEqual([m["content"] for m in loaded.conversation.messages], ["hello", "hi"])
        self.assertEqual(loaded.event_count, 1)
        self.assertIn(session.id, loaded.describe())

    def test_compaction_replay_keeps_only_the_snapshot(self):
        session = Session.create(self.directory, "s")
        for text in ("one", "two", "three"):
            session.append({"role": "user", "content": text})
        session.conversation.summary = "summary of one and two"
        session.conversation.messages = [session.conversation.messages[-1]]
        session.record_compact()
        session.append({"role": "assistant", "content": "after"})

        loaded = Session.load(self.directory, "latest")
        self.assertEqual(loaded.conversation.summary, "summary of one and two")
        self.assertEqual(
            [m["content"] for m in loaded.conversation.messages], ["three", "after"]
        )

    def test_system_replacement_replays(self):
        session = Session.create(self.directory, "old")
        session.record_system("new")
        loaded = Session.load(self.directory, "latest")
        self.assertEqual(loaded.conversation.system, "new")

    def test_resolve_missing_session(self):
        self.directory.mkdir(parents=True)
        with self.assertRaises(SessionError):
            resolve_session_path(self.directory, "nope")
        with self.assertRaises(SessionError):
            Session.load(self.directory, "latest")

    def test_load_by_id_and_with_extension(self):
        session = Session.create(self.directory, "s")
        session.append({"role": "user", "content": "x"})
        self.assertEqual(Session.load(self.directory, session.id).id, session.id)
        self.assertEqual(
            Session.load(self.directory, session.path.name).id, session.id
        )

    def test_latest_uses_mtime(self):
        first = Session.create(self.directory, "first")
        second = Session.create(self.directory, "second")
        os.utime(first.path, (1000, 1000))
        os.utime(second.path, (2000, 2000))
        self.assertEqual(latest_session(self.directory), second.path)

    def test_peek(self):
        session = Session.create(self.directory, "s", model="m")
        session.append({"role": "user", "content": "what is this?"})
        session.append({"role": "assistant", "content": "a test"})
        info = peek(session.path)
        self.assertEqual(info["model"], "m")
        self.assertEqual(info["messages"], 2)
        self.assertEqual(info["first_user"], "what is this?")
        self.assertGreater(info["size"], 0)

    def test_malformed_lines_are_skipped(self):
        session = Session.create(self.directory, "s")
        with session.path.open("a", encoding="utf-8") as handle:
            handle.write("{not json}\n")
            handle.write("\n")
        session.append({"role": "user", "content": "still here"})
        loaded = Session.load(self.directory, "latest")
        self.assertEqual(loaded.conversation.messages[-1]["content"], "still here")


if __name__ == "__main__":
    unittest.main()
