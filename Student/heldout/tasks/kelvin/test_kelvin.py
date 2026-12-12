import unittest
from kelvin import c_to_k, k_to_c


class TestKelvin(unittest.TestCase):
    def test_conversions(self):
        self.assertAlmostEqual(c_to_k(0), 273.15)
        self.assertAlmostEqual(c_to_k(100), 373.15)
        self.assertAlmostEqual(k_to_c(0), -273.15)
        self.assertAlmostEqual(k_to_c(310.15), 37.0)

    def test_round_trip(self):
        for c in (-40.0, 0.0, 21.5, 1000.0):
            self.assertAlmostEqual(k_to_c(c_to_k(c)), c)

    def test_below_absolute_zero(self):
        with self.assertRaises(ValueError):
            k_to_c(-0.01)
        with self.assertRaises(ValueError):
            c_to_k(-273.16)


if __name__ == "__main__":
    unittest.main()
