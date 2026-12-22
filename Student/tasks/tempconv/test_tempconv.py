import unittest
from tempconv import c_to_f, f_to_c


class TestTempConv(unittest.TestCase):
    def test_known_values(self):
        self.assertAlmostEqual(c_to_f(0.0), 32.0)
        self.assertAlmostEqual(c_to_f(100.0), 212.0)
        self.assertAlmostEqual(f_to_c(32.0), 0.0)
        self.assertAlmostEqual(f_to_c(212.0), 100.0)

    def test_roundtrip(self):
        for c in (-40.0, 0.0, 37.0, 99.9):
            self.assertAlmostEqual(f_to_c(c_to_f(c)), c, places=4)


if __name__ == "__main__":
    unittest.main()
