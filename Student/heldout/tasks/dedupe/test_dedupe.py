import unittest
from dedupe import dedupe


class TestDedupe(unittest.TestCase):
    def test_order_kept(self):
        self.assertEqual(dedupe([3, 1, 3, 2, 1]), [3, 1, 2])

    def test_key(self):
        self.assertEqual(dedupe(["a", "A", "b"], key=str.lower), ["a", "b"])
        rows = [{"id": 1, "v": "x"}, {"id": 1, "v": "y"}, {"id": 2, "v": "z"}]
        self.assertEqual(dedupe(rows, key=lambda r: r["id"]),
                         [{"id": 1, "v": "x"}, {"id": 2, "v": "z"}])

    def test_empty(self):
        self.assertEqual(dedupe([]), [])
