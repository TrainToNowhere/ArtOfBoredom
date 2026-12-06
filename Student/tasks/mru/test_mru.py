import unittest
from mru import MRUCache


class TestMRU(unittest.TestCase):
    def test_evicts_most_recent(self):
        c = MRUCache(2)
        c.put(1, 1)
        c.put(2, 2)
        c.get(1)          # 1 is now MRU
        c.put(3, 3)       # must evict 1, not 2
        self.assertEqual(c.get(1), -1)
        self.assertEqual(c.get(2), 2)
        self.assertEqual(c.get(3), 3)

    def test_put_update_is_access(self):
        c = MRUCache(2)
        c.put(1, 10)
        c.put(2, 20)
        c.put(1, 15)      # refresh 1 -> MRU
        c.put(3, 30)      # evicts 1
        self.assertEqual(c.get(1), -1)
        self.assertEqual(c.get(2), 20)


if __name__ == "__main__":
    unittest.main()
