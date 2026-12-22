import json
import unittest

from relay.deliver import deliver, settings


class RecordingTransport:
    def __init__(self) -> None:
        self.requests: list[tuple[str, bytes | None]] = []

    def __call__(self, url: str, body: bytes | None) -> bytes:
        self.requests.append((url, body))
        return b"accepted"


class RelayTest(unittest.TestCase):
    def test_settings_are_valid(self) -> None:
        section = settings()
        self.assertGreaterEqual(section.getint("retries"), 1)
        self.assertEqual(section.getint("timeout_s"), 5)
        self.assertEqual(section.getfloat("backoff_s"), 1.0)
        self.assertEqual(section.getint("max_payload_kb"), 256)

    def test_delivers_an_event_as_json(self) -> None:
        transport = RecordingTransport()
        self.assertEqual(deliver(transport, "https://partner.example/hook", {"order": "SO-1"}), b"accepted")
        [(url, body)] = transport.requests
        self.assertEqual(url, "https://partner.example/hook")
        self.assertEqual(json.loads(body or b""), {"order": "SO-1"})

    def test_rejects_oversized_events(self) -> None:
        with self.assertRaises(ValueError):
            deliver(RecordingTransport(), "https://partner.example/hook", {"blob": "x" * 300_000})


if __name__ == "__main__":
    unittest.main()
