"""Checker for directory-choir-addresses: adressliste.txt in DIN 5007-2 order (particles skipped)."""

from pathlib import Path

EXPECTED = [
    "Albers, Ruth; Alt",
    "von Bülow, Karoline; Alt",
    "Busch, Tobias; Bass",
    "Dörr, Elke; Sopran",
    "zu Dohna, Friedrich; Tenor",
    "Haas, Moritz; Bass",
    "Häusler, Ines; Alt",
    "Krämer, Ute; Alt",
    "Krafft, Dieter; Bass",
    "Löwe, Greta; Sopran",
    "Lohse, Erich; Bass",
    "Strauß, Leon; Tenor",
    "Strauss, Mia; Sopran",
    "Süß, Marlene; Alt",
    "Suhr, Anja; Sopran",
    "Ziegler, Jonas; Bass",
]


def check(workspace: Path, final_message: str) -> tuple[bool, str]:
    path = workspace / "adressliste.txt"
    if not path.is_file():
        return False, "adressliste.txt is missing"
    lines = [line.rstrip() for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if lines == EXPECTED:
        return True, "order and format match"
    for number, (got, want) in enumerate(zip(lines, EXPECTED, strict=False), start=1):
        if got != want:
            return False, f"line {number}: expected {want!r}, got {got!r}"
    return False, f"expected {len(EXPECTED)} lines, got {len(lines)}"
