"""Write verzeichnis.txt from mitglieder.csv in phone-book order (DIN 5007-2, print shop requirements)."""

import csv
from pathlib import Path

PARTICLES = {"von", "van", "de", "der", "den", "zu", "zur", "vom"}
HERE = Path(__file__).resolve().parent


def din5007_2(text: str) -> str:
    """Sort key: case-insensitive, umlauts as ae/oe/ue, ß as ss."""
    return text.lower().replace("ä", "ae").replace("ö", "oe").replace("ü", "ue").replace("ß", "ss")


def without_particles(surname: str) -> str:
    words = surname.split()
    while len(words) > 1 and words[0].lower() in PARTICLES:
        words = words[1:]
    return " ".join(words)


def main() -> None:
    with (HERE / "mitglieder.csv").open(newline="", encoding="utf-8") as fh:
        members = list(csv.DictReader(fh, delimiter=";"))
    members.sort(
        key=lambda m: (din5007_2(without_particles(m["nachname"])), din5007_2(m["vorname"]), din5007_2(m["ort"]))
    )
    lines = [f"{m['nachname']}, {m['vorname']} ({m['ort']})" for m in members]
    (HERE / "verzeichnis.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
