"""Checker for ledger-import-giro: ledger/2025-03.jsonl must equal the expected ledger (value dates, cents)."""

import json
from pathlib import Path

FIELDS = ("datum", "betrag_cent", "gegenpartei", "zweck")
EXPECTED = [
    ("2025-02-28", -8437, "Tankstelle Lechfeld", "Kartenzahlung 27.02. 18:42"),
    ("2025-03-03", 124900, "Autohaus Brandl GmbH", "Rechnung 2025-117 Inspektion"),
    ("2025-03-04", -61245, "Werkzeughandel Gruber KG", "Kd-Nr 88412 Lieferung 0221"),
    ("2025-03-07", 18990, "Maria Kessler", "Reparatur Rg 2025-121"),
    ("2025-03-08", -5798, "Baumarkt Süd", "Kartenzahlung 08.03. 10:15"),
    ("2025-03-10", -14300, "Stadtwerke Musterstadt", "Abschlag Strom März"),
    ("2025-03-14", -187712, "Finanzamt Musterstadt", "USt-VZ Februar 2025"),
    ("2025-03-15", -7910, "Tankstelle Lechfeld", "Kartenzahlung 15.03. 07:58"),
    ("2025-03-20", 9600, "Josef Brunner", "Rg 2025-130 Reifenwechsel"),
    ("2025-03-25", -49830, "Krankenkasse Süd", "Beitrag März"),
    ("2025-03-31", -231055, "Thomas Wagner", "Lohn März"),
    ("2025-03-31", -1290, "Musterbank", "Kontoführung März"),
    ("2025-04-01", -115000, "Immobilien Seitz", "Miete Werkstatt April"),
]


def check(workspace: Path, final_message: str) -> tuple[bool, str]:
    path = workspace / "ledger" / "2025-03.jsonl"
    if not path.is_file():
        return False, "ledger/2025-03.jsonl is missing"
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    expected = [dict(zip(FIELDS, values, strict=True)) for values in EXPECTED]
    if len(rows) != len(expected):
        return False, f"expected {len(expected)} rows, got {len(rows)}"
    for number, (row, want) in enumerate(zip(rows, expected, strict=True), start=1):
        if row != want:
            return False, f"row {number}: expected {want}, got {row}"
    return True, "ledger matches"
