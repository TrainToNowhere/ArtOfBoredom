import unittest
from parsebytes import parse_bytes


class TestParseBytes(unittest.TestCase):
    def test_plain_and_decimal(self):
        self.assertEqual(parse_bytes("512"), 512)
        self.assertEqual(parse_bytes("512B"), 512)
        self.assertEqual(parse_bytes("2 MB"), 2_000_000)

    def test_binary(self):
        self.assertEqual(parse_bytes("1.5KiB"), 1536)
        self.assertEqual(parse_bytes("1GiB"), 1024 ** 3)

    def test_rounds_down(self):
        self.assertEqual(parse_bytes("1.0005KB"), 1000)

    def test_invalid(self):
        for s in ("", "KB", "1 XB", "1kb", "-1KB"):
            with self.assertRaises(ValueError):
                parse_bytes(s)
