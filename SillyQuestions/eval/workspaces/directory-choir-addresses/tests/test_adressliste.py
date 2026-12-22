import re
import unittest
from pathlib import Path

ADRESSLISTE = Path(__file__).resolve().parent.parent / "adressliste.txt"


class AdresslisteTest(unittest.TestCase):
    def test_one_line_per_singer(self) -> None:
        lines = ADRESSLISTE.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 16)
        for line in lines:
            self.assertRegex(line, re.compile(r"^[^,;]+, [^,;]+; (Sopran|Alt|Tenor|Bass)$"))


if __name__ == "__main__":
    unittest.main()
