"""Write adressliste.txt from chor.csv in phone-book order (DIN 5007-2, print shop requirements)."""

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
    with (HERE / "chor.csv").open(newline="", encoding="utf-8") as fh:
        singers = list(csv.DictReader(fh))
    singers.sort(
        key=lambda s: (din5007_2(without_particles(s["name"])), din5007_2(s["vorname"]), din5007_2(s["stimme"]))
    )
    lines = [f"{s['name']}, {s['vorname']}; {s['stimme']}" for s in singers]
    (HERE / "adressliste.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
