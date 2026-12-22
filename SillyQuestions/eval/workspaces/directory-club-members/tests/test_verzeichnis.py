import re
import unittest
from pathlib import Path

VERZEICHNIS = Path(__file__).resolve().parent.parent / "verzeichnis.txt"


class VerzeichnisTest(unittest.TestCase):
    def setUp(self) -> None:
        self.lines = VERZEICHNIS.read_text(encoding="utf-8").splitlines()

    def test_one_line_per_member(self) -> None:
        self.assertEqual(len(self.lines), 19)
        for line in self.lines:
            self.assertRegex(line, re.compile(r"^[^,]+, [^,()]+ \([^()]+\)$"))

    def test_first_entry(self) -> None:
        self.assertEqual(self.lines[0], "von Aschenbach, Lena (Oberdorf)")

    def test_m_names(self) -> None:
        names = [line.split(" (")[0] for line in self.lines]
        start = names.index("Madsen, Erik")
        self.assertEqual(
            names[start : start + 7],
            [
                "Madsen, Erik",
                "Mädler, Paul",
                "Mahler, Sophie",
                "Müller, Anna",
                "Mueller, Ben",
                "Mulder, Tim",
                "Muth, Clara",
            ],
        )


if __name__ == "__main__":
    unittest.main()
