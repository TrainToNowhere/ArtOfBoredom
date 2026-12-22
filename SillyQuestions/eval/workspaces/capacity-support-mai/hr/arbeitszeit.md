# Arbeitszeit und Kapazitätsplanung

Gilt für den Standort Augsburg ab 1. Januar 2024.

1. **Vertragsstunden.** Wochenstunden und vertragliche Arbeitstage stehen in `team.csv`.
   Tagesstunden = Wochenstunden / Anzahl der vertraglichen Arbeitstage.
2. **Feiertage.** Die gesetzlichen Feiertage in Bayern (`hr/feiertage-bayern.txt`) sind frei.
3. **Urlaub.** Genehmigter Urlaub steht in `urlaub.csv` (von/bis einschließlich). Als Urlaubstag zählen nur
   vertragliche Arbeitstage, die nicht ohnehin frei sind.
4. **Kapazität.** Die verfügbaren Stunden eines Monats sind die Tagesstunden aller vertraglichen Arbeitstage des
   Monats, die weder Feiertag noch betrieblicher freier Tag (Betriebsvereinbarung, § 4) noch Urlaubstag sind.
   Krankheit wird nicht eingeplant.
5. **Überstunden.** Überstunden werden in der Zeiterfassung geführt und nicht in der Kapazität geplant.
