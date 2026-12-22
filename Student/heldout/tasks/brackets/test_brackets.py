import unittest
from brackets import is_balanced


class TestBrackets(unittest.TestCase):
    def test_balanced(self):
        for s in ("", "()", "([]{})", "a(b[c]{d}e)f", "{[()()]}"):
            self.assertTrue(is_balanced(s), s)

    def test_unbalanced(self):
        for s in ("(", ")", ")(", "([)]", "{[}", "((())", "]"):
            self.assertFalse(is_balanced(s), s)

    def test_other_characters_ignored(self):
        self.assertTrue(is_balanced("print('x') if a[0] else {}"))


if __name__ == "__main__":
    unittest.main()
