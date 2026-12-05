# Evaluationsübersicht — Fragments Learning Machine

Meshreihen auf dem RTX-4090-Server (Ollama, `qwen2.5-coder-local:latest` als 7B-Default,
`qwen3-coder-30b-a3b:latest` als Eskalation, `qwen3-embedding:0.6b` für Retrieval).
Corpus: 5 Tasks (`hello`, `rle`, `lru`, `semver`, `json_path`), Verifier = feste externe
`unittest`-Suites pro Task.

| Run | Tag | pass_rate | pass@1 | mem_hit | reframe | avg_lat_s | total_s | Notiz |
|---|---|---|---|---|---|---|---|---|
| Kalt (7B, ohne Code-Speicher) | `server_cold` | 0.80 | 0.40 | 0.00 | 0.40 | 16.77 | 83.87 | semver rejected |
| Warm (7B, Memory-Hits aktualisiert) | `server_warm` | 0.80 | 0.60 | 0.40 | 0.40 | 15.79 | 78.94 | Hits = Regeneration, kein Code-Replay |
| Eskalation 7B→30B (1. Versuch) | `server_escalated` | 1.00 | 0.60 | 0.00 | 0.20 | 12.55 | 62.77 | 5/5; semver via 30B |
| Cold (Code-Speicher + Replay) | `codegen_cold` | 0.60 | 0.60 | 0.00 | 0.40 | 13.22 | 66.12 | semver+json_path rejected (Varianz) |
| Warm (Code-Replay, weite Recall-Schwellen) | `codegen_warm2/3` | 0.80 | 0.80 | 0.80 | — | 9.81–10.17 | 50.86 | hello/rle/lru/json_path aus Memory gelöst; n_confirmed akkumuliert |
| Eskalation mit Korrektur-Loop + temp 0.3 | `final_escalated` | **1.00** | 0.40 | 0.00 | 0.20 | **21.44** | **107.18** | 5/5; semver sogar von 7B direkt (att=1) |

## Wichtigste Hebel (in Implementierungsreihenfolge)

1. **Proof-basierte Kanonisierung (§4.4):** Die verifizierte Lösung (Code) wird im
   Q-Mem-Eintrag gespeichert; bei einem Memory-Hit wird der Code geschrieben und erneut
   gegen die Tests verifiziert ("Memory-Hit ist eine Hypothese, kein Fakt").
2. **Anisotropie (§4.5, real gemessen):** `qwen3-embedding:0.6b`-Paraphrase-Ähnlichkeiten
   liegen bei 0.73–0.87. Recall-Schwellen großzügig (dense ≥ 0.72, Jaccard ≥ 0.30,
   Cluster-merge ≥ 0.78); Präzision filtert die Verifizierung.
3. **Building-Block-Merge in der Konsolidierung:** Einträge, die gegen dieselbe
   Testdatei verifiziert wurden, gehören zu einem Cluster (der Testfile ist die
   Spezifikation des Bausteins).
4. **Reward-Hacking-Schutz (§12):** Das Modell kann Tests nicht selbst bestimmen; der
   Verifier erzwingt die feste externe Suite.
5. **2-Stufen-Eskalation mit Teacher-Korrektur-Loop:** 7B (schnell) → 30B-A3B
   (deterministisch, temp 0.3) mit eigenem Korrektur-Loop (default 2) inkl. Fehler-Feedback.

## Erkenntnisse

- `semver` ist der Härteste für 7B-Q4 (mehrfach rejected), aber solvable durch die
  30B-Eskalation (2/2 im 1. Teacher-Versuch) und gelegentlich sogar direkt von 7B
  (Modellvarianz bei temp 0.7).
- Warme Läufe sind robust: Code-Replay → verifiziert grün → `n_confirmed` steigt,
  Latenz sinkt (4/5 Tasks aus Memory).
- **These 0 (Transfer, `eval_transfer.py`):** Die Testdatei als Baustein-Spezifikation
  kanonisiert (`make_llm_canonicalizer`, deterministisch temp 0.0) und macht
  verkleidete Neuwiederverwendungen exakt treffbar:
  `transfer_speckeys2` (warm) `pass_rate 1.0`, `pass@1 1.0`, `memory_hit_rate 1.0`,
  `avg 3.98 s`, `total 19.92 s` — vs. kalt `pass@1 0.2`, `total 141.6 s`.
- JSON-Ergebnisdateien dieser Tabelle: `server_*.json`, `codegen_*.json`,
  `final_escalated.json`, `base_v7.json`, `transfer_speckeys2.json`.
