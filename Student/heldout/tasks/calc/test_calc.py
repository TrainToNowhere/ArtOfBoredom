import unittest
from calc import evaluate


class TestCalc(unittest.TestCase):
    def test_precedence(self):
        self.assertAlmostEqual(evaluate("2+3*4"), 14)
        self.assertAlmostEqual(evaluate("(2+3)*4"), 20)
        self.assertAlmostEqual(evaluate("8/4/2"), 1)
        self.assertAlmostEqual(evaluate("10-4-3"), 3)

    def test_unary_and_decimals(self):
        self.assertAlmostEqual(evaluate("-3+5"), 2)
        self.assertAlmostEqual(evaluate("2*-(1.5+0.5)"), -4)

    def test_malformed(self):
        for s in ("", "2+", "(1+2", "1+2)", "3 4"):
            with self.assertRaises(ValueError):
                evaluate(s)
