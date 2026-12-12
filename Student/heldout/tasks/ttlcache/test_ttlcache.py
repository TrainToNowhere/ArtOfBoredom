import unittest
from ttlcache import TTLCache


class TestTTL(unittest.TestCase):
    def test_expiry(self):
        c = TTLCache(10)
        c.set("a", 1, now=0)
        self.assertEqual(c.get("a", now=9.9), 1)
        self.assertIsNone(c.get("a", now=10))
        self.assertEqual(c.get("a", now=11, default="d"), "d")

    def test_reset_on_set(self):
        c = TTLCache(5)
        c.set("a", 1, now=0)
        c.set("a", 2, now=4)
        self.assertEqual(c.get("a", now=8), 2)

    def test_len_counts_live(self):
        c = TTLCache(5)
        c.set("a", 1, now=0)
        c.set("b", 2, now=3)
        self.assertEqual(len(c), 2)
        c.get("b", now=6)
        self.assertEqual(len(c), 1)
