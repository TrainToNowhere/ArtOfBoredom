import unittest
from unittest import mock

from sync.catalog import fetch_catalog, settings
from sync.httpclient import TransportError


class FlakyTransport:
    """Fails the first `failures` requests with a temporary error, then answers."""

    def __init__(self, failures: int) -> None:
        self.failures = failures
        self.calls = 0

    def __call__(self, url: str, body: bytes | None) -> bytes:
        self.calls += 1
        if self.calls <= self.failures:
            raise TransportError("503 Service Unavailable")
        return b"A-100\nA-200\n"


@mock.patch("sync.httpclient.time.sleep")
class CatalogSyncTest(unittest.TestCase):
    def test_survives_three_failed_requests(self, _sleep: mock.Mock) -> None:
        self.assertEqual(fetch_catalog(FlakyTransport(failures=3)), ["A-100", "A-200"])

    def test_gives_up_after_the_third_retry(self, _sleep: mock.Mock) -> None:
        transport = FlakyTransport(failures=100)
        with self.assertRaises(TransportError):
            fetch_catalog(transport)
        self.assertEqual(transport.calls, 4)

    def test_other_settings_are_unchanged(self, _sleep: mock.Mock) -> None:
        section = settings()
        self.assertEqual(section["base_url"], "https://api.supplier.example/v2")
        self.assertEqual(section.getint("timeout_s"), 10)
        self.assertEqual(section.getfloat("backoff_s"), 2.0)


if __name__ == "__main__":
    unittest.main()
