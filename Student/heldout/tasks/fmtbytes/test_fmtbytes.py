import unittest
from fmtbytes import format_bytes


class TestFormatBytes(unittest.TestCase):
    def test_bytes(self):
        self.assertEqual(format_bytes(0), "0 B")
        self.assertEqual(format_bytes(1023), "1023 B")

    def test_units(self):
        self.assertEqual(format_bytes(1024), "1.0 KiB")
        self.assertEqual(format_bytes(1536), "1.5 KiB")
        self.assertEqual(format_bytes(5 * 1024 ** 2), "5.0 MiB")
        self.assertEqual(format_bytes(3 * 1024 ** 4), "3.0 TiB")

    def test_negative(self):
        with self.assertRaises(ValueError):
            format_bytes(-1)
