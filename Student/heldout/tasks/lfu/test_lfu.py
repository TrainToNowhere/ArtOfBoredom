import unittest
from lfu import LFUCache


class TestLFU(unittest.TestCase):
    def test_evicts_least_frequent(self):
        c = LFUCache(2)
        c.put(1, 1)
        c.put(2, 2)
        c.get(1)
        c.get(1)
        c.get(2)
        c.put(3, 3)          # 2 has fewer accesses than 1
        self.assertEqual(c.get(2), -1)
        self.assertEqual(c.get(1), 1)
        self.assertEqual(c.get(3), 3)

    def test_tie_breaks_by_recency(self):
        c = LFUCache(2)
        c.put(1, 1)
        c.put(2, 2)          # both one access, 1 is older
        c.put(3, 3)
        self.assertEqual(c.get(1), -1)
        self.assertEqual(c.get(2), 2)

    def test_update_counts_as_access(self):
        c = LFUCache(2)
        c.put(1, 1)
        c.put(2, 2)
        c.put(1, 10)
        c.put(3, 3)
        self.assertEqual(c.get(1), 10)
        self.assertEqual(c.get(2), -1)
