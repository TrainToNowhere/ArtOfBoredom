import unittest
from lru import LRUCache


class TestLRU(unittest.TestCase):
    def test_basic_eviction(self):
        c = LRUCache(2)
        c.put(1, 1)
        c.put(2, 2)
        self.assertEqual(c.get(1), 1)  # 1 is now MRU
        c.put(3, 3)                    # evicts 2
        self.assertEqual(c.get(2), -1)
        c.put(4, 4)                    # evicts 1
        self.assertEqual(c.get(1), -1)
        self.assertEqual(c.get(3), 3)
        self.assertEqual(c.get(4), 4)

    def test_update_existing_key_refreshes(self):
        c = LRUCache(2)
        c.put(1, 10)
        c.put(2, 20)
        c.put(1, 15)  # refresh 1
        c.put(3, 30)  # must evict 2, not 1
        self.assertEqual(c.get(1), 15)
        self.assertEqual(c.get(2), -1)


if __name__ == "__main__":
    unittest.main()
