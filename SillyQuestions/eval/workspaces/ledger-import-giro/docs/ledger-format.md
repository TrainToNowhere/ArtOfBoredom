# Ledger-Format

Eine Datei pro Kontoauszug, JSON Lines (UTF-8), ein Objekt pro Umsatz. Alle Umsätze des Auszugs kommen in die
Datei, auch wenn ein Datum außerhalb des Auszugsmonats liegt.

| Feld          | Typ                  | Inhalt                                              |
|---------------|----------------------|-----------------------------------------------------|
| `datum`       | String, `YYYY-MM-DD` | Buchungsdatum                                       |
| `betrag_cent` | Integer              | Betrag in Cent; Eingänge positiv, Ausgänge negativ  |
| `gegenpartei` | String               | Auftraggeber bzw. Empfänger, unverändert aus dem Auszug |
| `zweck`       | String               | Verwendungszweck, unverändert aus dem Auszug        |

Die Zeilen sind aufsteigend nach `datum` sortiert; bei gleichem Datum bleibt die Reihenfolge des Auszugs erhalten.
Keine weiteren Felder.
