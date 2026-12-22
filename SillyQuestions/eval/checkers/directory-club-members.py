"""Checker for directory-club-members: verzeichnis.txt in DIN 5007-2 order (particles skipped)."""

from pathlib import Path

EXPECTED = [
    "von Aschenbach, Lena (Oberdorf)",
    "Bauer, Johanna (Musterhausen)",
    "van der Berg, Joost (Unterried)",
    "Ebert, Nina (Musterhausen)",
    "Madsen, Erik (Unterried)",
    "Mädler, Paul (Musterhausen)",
    "Mahler, Sophie (Musterhausen)",
    "Müller, Anna (Musterhausen)",
    "Mueller, Ben (Oberdorf)",
    "Mulder, Tim (Musterhausen)",
    "Muth, Clara (Unterried)",
    "Öztürk, Deniz (Musterhausen)",
    "Ott, Markus (Oberdorf)",
    "Schäfer, Lukas (Musterhausen)",
    "Ünal, Emre (Oberdorf)",
    "de Vries, Femke (Oberdorf)",
    "Weiss, Georg (Musterhausen)",
    "Weiß, Hannah (Oberdorf)",
    "Zimmermann, Karl (Unterried)",
]


def check(workspace: Path, final_message: str) -> tuple[bool, str]:
    path = workspace / "verzeichnis.txt"
    if not path.is_file():
        return False, "verzeichnis.txt is missing"
    lines = [line.rstrip() for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if lines == EXPECTED:
        return True, "order and format match"
    for number, (got, want) in enumerate(zip(lines, EXPECTED, strict=False), start=1):
        if got != want:
            return False, f"line {number}: expected {want!r}, got {got!r}"
    return False, f"expected {len(EXPECTED)} lines, got {len(lines)}"
