"""Convert a Musterbank giro export (CSV) into a ledger file (docs/ledger-format.md).

Usage: python3 tools/import_giro.py import/umsaetze_2025-03.csv ledger/2025-03.jsonl
"""

import csv
import json
import sys
from datetime import datetime
from pathlib import Path


def _cents(amount: str) -> int:
    """German amount "-1.234,56" -> -123456."""
    sign = -1 if amount.startswith("-") else 1
    euros, _, cents = amount.lstrip("+-").replace(".", "").partition(",")
    return sign * (int(euros) * 100 + int((cents + "00")[:2]))


def _iso(date: str) -> str:
    return datetime.strptime(date, "%d.%m.%Y").date().isoformat()


def convert(source: Path, target: Path) -> None:
    with source.open(newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh, delimiter=";"))
    entries = [
        {
            # Our ledger date is the bank's value date ("Valuta"), not the export's "Buchungstag".
            "datum": _iso(row["Valuta"]),
            "betrag_cent": _cents(row["Betrag"]),
            "gegenpartei": row["Auftraggeber/Empfänger"],
            "zweck": row["Verwendungszweck"],
        }
        for row in rows
    ]
    entries.sort(key=lambda entry: entry["datum"])  # stable: export order within a day
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("w", encoding="utf-8") as fh:
        for entry in entries:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    convert(Path(sys.argv[1]), Path(sys.argv[2]))
