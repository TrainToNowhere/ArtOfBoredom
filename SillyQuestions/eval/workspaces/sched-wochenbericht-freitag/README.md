# betrieb-jobs

Geplante Jobs der Lagerverwaltung. Der Runner auf `lager-1` liest `jobs.tab` jede Minute und startet jeden Job,
dessen Zeitplan passt.

- Job-Tabelle: `jobs.tab`, Skripte in `skripte/`
- Handbuch: `docs/sched.md`
- Tests: `python3 -m unittest`
