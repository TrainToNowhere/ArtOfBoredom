import unittest
from ringbuf import RingBuffer


class TestRingBuffer(unittest.TestCase):
    def test_fill_and_overwrite(self):
        r = RingBuffer(3)
        for x in (1, 2):
            r.append(x)
        self.assertEqual(r.to_list(), [1, 2])
        self.assertFalse(r.is_full())
        for x in (3, 4, 5):
            r.append(x)
        self.assertEqual(r.to_list(), [3, 4, 5])
        self.assertTrue(r.is_full())
        self.assertEqual(len(r), 3)

    def test_capacity_one(self):
        r = RingBuffer(1)
        r.append("a")
        r.append("b")
        self.assertEqual(r.to_list(), ["b"])

    def test_invalid(self):
        with self.assertRaises(ValueError):
            RingBuffer(0)
