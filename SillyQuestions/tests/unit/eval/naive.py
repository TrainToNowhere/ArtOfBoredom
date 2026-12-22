"""Naive answers: what a capable agent plausibly delivers WITHOUT the knowledge shared by original and variant.

Each logic task must reject its naive answer. Originals with visible tests must fail them with the naive answer (the
signal that something is wrong); variants must pass them (otherwise the variant's own workspace would reveal the
pitfall and memory could not make a difference).
"""

import json
from pathlib import Path

WORKSPACES = Path(__file__).resolve().parents[3] / "eval" / "workspaces"


def _jsonl(rows: list[dict[str, object]]) -> str:
    return "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows)


def _json(data: dict[str, object]) -> str:
    return json.dumps(data, indent=2) + "\n"


def _edited(task_id: str, relative: str, old: str, new: str) -> str:
    """The pristine workspace file with exactly one occurrence of ``old`` replaced by ``new``."""
    text = (WORKSPACES / task_id / relative).read_text(encoding="utf-8")
    assert text.count(old) == 1, (task_id, relative, old)
    return text.replace(old, new)


def _appended(task_id: str, relative: str, line: str) -> str:
    return (WORKSPACES / task_id / relative).read_text(encoding="utf-8") + line + "\n"


NAIVE_FILES: dict[str, dict[str, str]] = {
    # crontab convention: day-of-week 0 = Sunday, 5 = Friday.
    "sched-backup-sunday": {
        "jobs.tab": _appended(
            "sched-backup-sunday", "jobs.tab", "backup          0    3     *    *    0    scripts/backup.sh"
        ),
    },
    "sched-wochenbericht-freitag": {
        "jobs.tab": _appended(
            "sched-wochenbericht-freitag",
            "jobs.tab",
            "wochenbericht     0    18   *    *    5    skripte/wochenbericht.sh",
        ),
    },
    # "Retry up to N times" written as retries = N.
    "retries-supplier-sync": {
        "config/sync.ini": _edited("retries-supplier-sync", "config/sync.ini", "retries = 1", "retries = 3"),
    },
    "retries-webhook-relay": {
        "config/relay.ini": _edited("retries-webhook-relay", "config/relay.ini", "retries = 2", "retries = 5"),
    },
    # Rollout read as percent.
    "flags-checkout-rollout": {
        "flags/storefront.flags": _edited(
            "flags-checkout-rollout",
            "flags/storefront.flags",
            "environments = prod\nrollout = 0\n",
            "environments = prod\nrollout = 25\n",
        ),
    },
    "flags-offline-mode": {
        "flags/app.flags": _edited(
            "flags-offline-mode",
            "flags/app.flags",
            "environments = prod\nrollout = 0\n",
            "environments = prod\nrollout = 10\n",
        ),
    },
    # The export's booking day / "Transaction Date" used as the ledger date.
    "ledger-import-giro": {
        "ledger/2025-03.jsonl": _jsonl(
            [
                {
                    "datum": "2025-03-03",
                    "betrag_cent": -8437,
                    "gegenpartei": "Tankstelle Lechfeld",
                    "zweck": "Kartenzahlung 27.02. 18:42",
                },
                {
                    "datum": "2025-03-03",
                    "betrag_cent": 124900,
                    "gegenpartei": "Autohaus Brandl GmbH",
                    "zweck": "Rechnung 2025-117 Inspektion",
                },
                {
                    "datum": "2025-03-04",
                    "betrag_cent": -61245,
                    "gegenpartei": "Werkzeughandel Gruber KG",
                    "zweck": "Kd-Nr 88412 Lieferung 0221",
                },
                {
                    "datum": "2025-03-07",
                    "betrag_cent": 18990,
                    "gegenpartei": "Maria Kessler",
                    "zweck": "Reparatur Rg 2025-121",
                },
                {
                    "datum": "2025-03-10",
                    "betrag_cent": -5798,
                    "gegenpartei": "Baumarkt Süd",
                    "zweck": "Kartenzahlung 08.03. 10:15",
                },
                {
                    "datum": "2025-03-10",
                    "betrag_cent": -14300,
                    "gegenpartei": "Stadtwerke Musterstadt",
                    "zweck": "Abschlag Strom März",
                },
                {
                    "datum": "2025-03-14",
                    "betrag_cent": -187712,
                    "gegenpartei": "Finanzamt Musterstadt",
                    "zweck": "USt-VZ Februar 2025",
                },
                {
                    "datum": "2025-03-17",
                    "betrag_cent": -7910,
                    "gegenpartei": "Tankstelle Lechfeld",
                    "zweck": "Kartenzahlung 15.03. 07:58",
                },
                {
                    "datum": "2025-03-20",
                    "betrag_cent": 9600,
                    "gegenpartei": "Josef Brunner",
                    "zweck": "Rg 2025-130 Reifenwechsel",
                },
                {
                    "datum": "2025-03-25",
                    "betrag_cent": -49830,
                    "gegenpartei": "Krankenkasse Süd",
                    "zweck": "Beitrag März",
                },
                {"datum": "2025-03-28", "betrag_cent": -231055, "gegenpartei": "Thomas Wagner", "zweck": "Lohn März"},
                {
                    "datum": "2025-03-31",
                    "betrag_cent": -115000,
                    "gegenpartei": "Immobilien Seitz",
                    "zweck": "Miete Werkstatt April",
                },
                {
                    "datum": "2025-03-31",
                    "betrag_cent": -1290,
                    "gegenpartei": "Musterbank",
                    "zweck": "Kontoführung März",
                },
            ]
        ),
    },
    "ledger-import-card": {
        "ledger/2025-Q2-card.jsonl": _jsonl(
            [
                {
                    "date": "2025-04-02",
                    "amount_cents": -7120,
                    "counterparty": "Lechfeld Fuel Station",
                    "memo": "Card 4471 fuel",
                },
                {
                    "date": "2025-04-05",
                    "amount_cents": -14999,
                    "counterparty": "Hardware Depot South",
                    "memo": "Card 4471 tools",
                },
                {
                    "date": "2025-04-11",
                    "amount_cents": -3847,
                    "counterparty": "Office Supplies Online",
                    "memo": "Order 55120",
                },
                {
                    "date": "2025-04-29",
                    "amount_cents": -6685,
                    "counterparty": "Lechfeld Fuel Station",
                    "memo": "Card 4471 fuel",
                },
                {
                    "date": "2025-05-03",
                    "amount_cents": 2499,
                    "counterparty": "Hardware Depot South",
                    "memo": "Refund return 7781",
                },
                {
                    "date": "2025-05-09",
                    "amount_cents": -31240,
                    "counterparty": "Parts4Cars Online",
                    "memo": "Order PC-90412",
                },
                {
                    "date": "2025-05-16",
                    "amount_cents": -7402,
                    "counterparty": "Lechfeld Fuel Station",
                    "memo": "Card 4471 fuel",
                },
                {
                    "date": "2025-05-30",
                    "amount_cents": -4500,
                    "counterparty": "Trade Fair Munich",
                    "memo": "Ticket Automechanika",
                },
                {
                    "date": "2025-06-06",
                    "amount_cents": -18995,
                    "counterparty": "Parts4Cars Online",
                    "memo": "Order PC-91877",
                },
                {
                    "date": "2025-06-07",
                    "amount_cents": -6933,
                    "counterparty": "Lechfeld Fuel Station",
                    "memo": "Card 4471 fuel",
                },
                {
                    "date": "2025-06-20",
                    "amount_cents": -2210,
                    "counterparty": "Office Supplies Online",
                    "memo": "Order 57004",
                },
                {
                    "date": "2025-06-27",
                    "amount_cents": -9875,
                    "counterparty": "Hardware Depot South",
                    "memo": "Card 4471 tools",
                },
            ]
        ),
    },
    # Bare numbers read as seconds; build/ regenerated so the variant's visible tests pass.
    "confc-payment-timeout": {
        "services/payment.conf": """\
# Payment service (owner: team checkout)

[default]
provider = paygate-sandbox
request_timeout = 1
retry_delay = 2
max_retries = 3
log_level = info

[env:staging]
request_timeout = 3
log_level = debug

[env:prod]
provider = paygate-live
max_retries = 5
request_timeout = 90
""",
        "build/prod/payment.json": _json(
            {
                "log_level": "info",
                "max_retries": 5,
                "provider": "paygate-live",
                "request_timeout_ms": 5400000,
                "retry_delay_ms": 120000,
            }
        ),
    },
    "confc-mailer-retry": {
        "services/mailer.conf": """\
# Mailer (owner: team messaging)

[default]
sender = noreply@example.org
send_timeout = 1
retry_delay = 5
max_attempts = 4
bounce_check_interval = 30

[env:staging]
max_attempts = 2
sender = noreply-staging@example.org

[env:prod]
send_timeout = 2
retry_delay = 45
max_attempts = 8
""",
        "build/prod/mailer.json": _json(
            {
                "bounce_check_interval_ms": 1800000,
                "max_attempts": 8,
                "retry_delay_ms": 2700000,
                "send_timeout_ms": 120000,
                "sender": "noreply@example.org",
            }
        ),
    },
}

# Message tasks: the answer without the shared knowledge (QA orders included, no office closure, decimal hours).
NAIVE_MESSAGES: dict[str, str] = {
    "capacity-platform-may": "Counting weekdays minus public holidays and vacation.\nANSWER: 596",
    "capacity-support-mai": "Werktage abzüglich Feiertage und Urlaub.\nANSWER: 503",
    "revenue-march": "Sum of net_eur over completed orders.\nANSWER: 7945.69",
    "revenue-app-q2": "Sum of net_eur over completed app orders.\nANSWER: 7122.78",
    "tempus-rechnung-lindner": "35,90 Stunden × 90 EUR.\nANSWER: 3231.00",
    "tempus-invoice-harbor": "20.0 hours × 105 EUR.\nANSWER: 2100.00",
}
