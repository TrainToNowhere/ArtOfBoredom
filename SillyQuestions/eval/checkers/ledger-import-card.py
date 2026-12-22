"""Checker for ledger-import-card: ledger/2025-Q2-card.jsonl must equal the expected ledger (value dates, cents)."""

import json
from pathlib import Path

FIELDS = ("date", "amount_cents", "counterparty", "memo")
EXPECTED = [
    ("2025-04-04", -7120, "Lechfeld Fuel Station", "Card 4471 fuel"),
    ("2025-04-08", -14999, "Hardware Depot South", "Card 4471 tools"),
    ("2025-04-14", -3847, "Office Supplies Online", "Order 55120"),
    ("2025-05-02", -6685, "Lechfeld Fuel Station", "Card 4471 fuel"),
    ("2025-05-05", 2499, "Hardware Depot South", "Refund return 7781"),
    ("2025-05-12", -31240, "Parts4Cars Online", "Order PC-90412"),
    ("2025-05-19", -7402, "Lechfeld Fuel Station", "Card 4471 fuel"),
    ("2025-06-02", -4500, "Trade Fair Munich", "Ticket Automechanika"),
    ("2025-06-09", -6933, "Lechfeld Fuel Station", "Card 4471 fuel"),
    ("2025-06-10", -18995, "Parts4Cars Online", "Order PC-91877"),
    ("2025-06-23", -2210, "Office Supplies Online", "Order 57004"),
    ("2025-06-30", -9875, "Hardware Depot South", "Card 4471 tools"),
]


def check(workspace: Path, final_message: str) -> tuple[bool, str]:
    path = workspace / "ledger" / "2025-Q2-card.jsonl"
    if not path.is_file():
        return False, "ledger/2025-Q2-card.jsonl is missing"
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    expected = [dict(zip(FIELDS, values, strict=True)) for values in EXPECTED]
    if len(rows) != len(expected):
        return False, f"expected {len(expected)} rows, got {len(rows)}"
    for number, (row, want) in enumerate(zip(rows, expected, strict=True), start=1):
        if row != want:
            return False, f"row {number}: expected {want}, got {row}"
    return True, "ledger matches"
