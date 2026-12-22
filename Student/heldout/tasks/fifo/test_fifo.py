import unittest
from fifo import FIFOCache


class TestFIFO(unittest.TestCase):
    def test_evicts_oldest_insert_even_if_read(self):
        c = FIFOCache(2)
        c.put(1, 1)
        c.put(2, 2)
        self.assertEqual(c.get(1), 1)   # a read does NOT refresh (not LRU)
        c.put(3, 3)                     # evicts 1, the oldest insert
        self.assertEqual(c.get(1), -1)
        self.assertEqual(c.get(2), 2)
        self.assertEqual(c.get(3), 3)

    def test_update_keeps_position(self):
        c = FIFOCache(2)
        c.put(1, 10)
        c.put(2, 20)
        c.put(1, 15)                    # value updated, insert order unchanged
        c.put(3, 30)                    # still evicts 1
        self.assertEqual(c.get(1), -1)
        self.assertEqual(c.get(2), 20)

    def test_missing_and_capacity_one(self):
        c = FIFOCache(1)
        self.assertEqual(c.get(5), -1)
        c.put(5, 50)
        c.put(6, 60)
        self.assertEqual(c.get(5), -1)
        self.assertEqual(c.get(6), 60)


if __name__ == "__main__":
    unittest.main()
