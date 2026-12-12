import unittest
from rpn import eval_rpn


class TestRPN(unittest.TestCase):
    def test_basic(self):
        self.assertEqual(eval_rpn(["2", "1", "+", "3", "*"]), 9)
        self.assertEqual(eval_rpn(["4", "13", "5", "/", "+"]), 6)

    def test_truncation_toward_zero(self):
        self.assertEqual(eval_rpn(["-7", "2", "/"]), -3)
        self.assertEqual(eval_rpn(["7", "-2", "/"]), -3)

    def test_errors(self):
        for toks in (["1", "+"], ["1", "2"], [], ["1", "x", "+"]):
            with self.assertRaises(ValueError):
                eval_rpn(toks)
        with self.assertRaises(ZeroDivisionError):
            eval_rpn(["1", "0", "/"])
