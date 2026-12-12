import unittest
from chunks import chunked


class TestChunked(unittest.TestCase):
    def test_even_and_uneven(self):
        self.assertEqual(chunked([1, 2, 3, 4], 2), [[1, 2], [3, 4]])
        self.assertEqual(chunked([1, 2, 3, 4, 5], 2), [[1, 2], [3, 4], [5]])

    def test_large_size_and_empty(self):
        self.assertEqual(chunked([1, 2], 5), [[1, 2]])
        self.assertEqual(chunked([], 3), [])

    def test_invalid(self):
        with self.assertRaises(ValueError):
            chunked([1], 0)
