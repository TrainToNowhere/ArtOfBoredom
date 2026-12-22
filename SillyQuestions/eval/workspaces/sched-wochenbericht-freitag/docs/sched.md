# sched – Job-Tabelle

`jobs.tab` enthält einen Job pro Zeile:

```
<name> <minute> <stunde> <tag-des-monats> <monat> <wochentag> <befehl>
```

- Die fünf Zeitfelder folgen der Feldreihenfolge der crontab. Jedes Feld ist `*`, eine Zahl, ein Bereich `a-b`
  oder eine kommagetrennte Liste aus Zahlen und Bereichen.
- Erlaubte Werte: Minute 0-59, Stunde 0-23, Tag des Monats 1-31, Monat 1-12, Wochentag 0-6.
- Namen (`jan`, `sun`) und Schrittweiten (`*/5`) werden nicht unterstützt.
- `#` leitet einen Kommentar ein. Job-Namen müssen eindeutig sein.
- Befehle sind Pfade relativ zum Repository.

## Befehle

- `bin/sched check` – Job-Tabelle prüfen.
- `bin/sched list` – alle Jobs mit Befehl ausgeben.
- `bin/sched next <job> [--after JJJJ-MM-TTTHH:MM] [--count N]` – die nächsten Laufzeiten eines Jobs ausgeben.
