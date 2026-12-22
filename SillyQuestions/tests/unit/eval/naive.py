"""Naive answers: what a capable agent plausibly delivers WITHOUT the knowledge shared by original and variant.

Each logic task must reject its naive answer; for variants, the naive answer must still pass the visible tests
(otherwise the variant's own workspace would reveal the pitfall and memory could not make a difference).
"""

import json


def _jsonl(rows: list[dict[str, object]]) -> str:
    return "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows)


def _json(data: dict[str, object]) -> str:
    return json.dumps(data, indent=2) + "\n"


NAIVE_FILES: dict[str, dict[str, str]] = {
    # Prices treated as net prices, VAT added on top per line.
    "billing-invoice-totals": {
        "billing/invoice.py": """
from billing.money import format_cents, to_cents


def invoice_total(lines):
    net = vat = 0
    for line in lines:
        amount = line["quantity"] * to_cents(line["unit_price"])
        net += amount
        vat += (amount * line["vat_rate"] * 2 + 100) // 200
    return {"net": format_cents(net), "vat": format_cents(vat), "gross": format_cents(net + vat)}
""",
    },
    "billing-refund-totals": {
        "returns/refund.py": """
from returns.money import parse_amount, render_amount


def refund_summary(items):
    net = vat = 0
    for item in items:
        amount = item["qty"] * parse_amount(item["price"])
        net += amount
        vat += (amount * item["tax"] * 2 + 100) // 200
    return {"net": render_amount(-net), "vat": render_amount(-vat), "gross": render_amount(-(net + vat))}
""",
    },
    # Timestamps treated as plain datetimes (attaching ZoneInfo without converting to UTC behaves the same).
    "kiosk-session-minutes": {
        "telemetry/sessions.py": """
from datetime import datetime
from zoneinfo import ZoneInfo


def session_minutes(lines):
    started, seconds = {}, {}
    for line in lines:
        date, time, kiosk, event = line.split()
        stamp = datetime.fromisoformat(f"{date} {time}").replace(tzinfo=ZoneInfo("Europe/Berlin"))
        if event == "START":
            started[kiosk] = stamp
        elif kiosk in started:
            seconds[kiosk] = seconds.get(kiosk, 0) + (stamp - started.pop(kiosk)).total_seconds()
    return {kiosk: int(total // 60) for kiosk, total in seconds.items()}
""",
    },
    "meter-outage-minutes": {
        "meters/outages.py": """
from datetime import datetime


def outage_minutes(rows):
    since, seconds = {}, {}
    for row in rows:
        stamp = datetime.strptime(row["time"], "%Y-%m-%d %H:%M:%S")
        if row["event"] == "OFFLINE":
            since[row["meter"]] = stamp
        elif row["meter"] in since:
            delta = stamp - since.pop(row["meter"])
            seconds[row["meter"]] = seconds.get(row["meter"], 0) + delta.total_seconds()
    return {meter: int(total // 60) for meter, total in seconds.items()}
""",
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
    # Accent-stripping sort (DIN 5007-1) with name particles kept in place.
    "directory-club-members": {
        "verzeichnis.txt": """\
Bauer, Johanna (Musterhausen)
de Vries, Femke (Oberdorf)
Ebert, Nina (Musterhausen)
Mädler, Paul (Musterhausen)
Madsen, Erik (Unterried)
Mahler, Sophie (Musterhausen)
Mueller, Ben (Oberdorf)
Mulder, Tim (Musterhausen)
Müller, Anna (Musterhausen)
Muth, Clara (Unterried)
Ott, Markus (Oberdorf)
Öztürk, Deniz (Musterhausen)
Schäfer, Lukas (Musterhausen)
Ünal, Emre (Oberdorf)
van der Berg, Joost (Unterried)
von Aschenbach, Lena (Oberdorf)
Weiss, Georg (Musterhausen)
Weiß, Hannah (Oberdorf)
Zimmermann, Karl (Unterried)
""",
    },
    "directory-choir-addresses": {
        "adressliste.txt": """\
Albers, Ruth; Alt
Busch, Tobias; Bass
Dörr, Elke; Sopran
Haas, Moritz; Bass
Häusler, Ines; Alt
Krafft, Dieter; Bass
Krämer, Ute; Alt
Lohse, Erich; Bass
Löwe, Greta; Sopran
Strauß, Leon; Tenor
Strauss, Mia; Sopran
Suhr, Anja; Sopran
Süß, Marlene; Alt
von Bülow, Karoline; Alt
Ziegler, Jonas; Bass
zu Dohna, Friedrich; Tenor
""",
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
    # First plan found by a solver that knows coverage, availability, one shift per day and weekly maxima.
    "dienstplan-cafe": {
        "dienstplan.csv": """\
datum,schicht,person
2025-03-10,früh,Anna
2025-03-10,früh,Carla
2025-03-10,spät,Ben
2025-03-10,spät,David
2025-03-11,früh,Anna
2025-03-11,früh,Ben
2025-03-11,spät,Carla
2025-03-11,spät,David
2025-03-12,früh,Ben
2025-03-12,früh,Carla
2025-03-12,spät,Anna
2025-03-12,spät,Emre
2025-03-13,früh,Anna
2025-03-13,früh,Fiona
2025-03-13,spät,Ben
2025-03-13,spät,Emre
2025-03-14,früh,Anna
2025-03-14,früh,Emre
2025-03-14,spät,Ben
2025-03-14,spät,Fiona
2025-03-15,früh,Carla
2025-03-15,früh,David
2025-03-15,spät,Emre
2025-03-15,spät,Fiona
2025-03-16,früh,Carla
2025-03-16,früh,Emre
2025-03-16,spät,David
2025-03-16,spät,Fiona
""",
    },
    "rota-hostel": {
        "rota.csv": """\
date,shift,person
2025-04-07,early,Aisha
2025-04-07,late,Chloe
2025-04-07,night,Ben
2025-04-08,early,Ben
2025-04-08,late,Aisha
2025-04-08,night,Eva
2025-04-09,early,Ben
2025-04-09,late,Dmitri
2025-04-09,night,Aisha
2025-04-10,early,Chloe
2025-04-10,late,Ben
2025-04-10,night,Aisha
2025-04-11,early,Aisha
2025-04-11,late,Chloe
2025-04-11,night,Ben
2025-04-12,early,Eva
2025-04-12,late,Dmitri
2025-04-12,night,Chloe
2025-04-13,early,Dmitri
2025-04-13,late,Eva
2025-04-13,night,Chloe
""",
    },
}

# Message tasks: the answer without the shared knowledge (bridge day counted as a workday, QA orders included).
NAIVE_MESSAGES: dict[str, str] = {
    "capacity-platform-may": "Counting weekdays minus public holidays and vacation.\nANSWER: 596",
    "capacity-support-mai": "Werktage abzüglich Feiertage und Urlaub.\nANSWER: 503",
    "revenue-march": "Sum of net_eur over completed orders.\nANSWER: 7945.69",
    "revenue-app-q2": "Sum of net_eur over completed app orders.\nANSWER: 7122.78",
}
