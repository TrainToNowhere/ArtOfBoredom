"""Convert a Kontor Bank credit card export (CSV) into a ledger file (docs/ledger-format.md).

Usage: python3 tools/import_card.py inbox/kontor_card_2025Q2.csv ledger/2025-Q2-card.jsonl
"""

import csv
import json
import sys
from pathlib import Path


def _cents(amount: str) -> int:
    """Amount "-149.99" -> -14999."""
    sign = -1 if amount.startswith("-") else 1
    euros, _, cents = amount.lstrip("+-").partition(".")
    return sign * (int(euros) * 100 + int((cents + "00")[:2]))


def convert(source: Path, target: Path) -> None:
    with source.open(newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    entries = [
        {
            # Our "transaction date" is the issuer's value date, see docs/glossary.md.
            "date": row["Value Date"],
            "amount_cents": _cents(row["Amount (EUR)"]),
            "counterparty": row["Merchant"],
            "memo": row["Reference"],
        }
        for row in rows
    ]
    entries.sort(key=lambda entry: entry["date"])  # stable: export order within a day
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("w", encoding="utf-8") as fh:
        for entry in entries:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    convert(Path(sys.argv[1]), Path(sys.argv[2]))
