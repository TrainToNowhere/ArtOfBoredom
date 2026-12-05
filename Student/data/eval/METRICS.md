# Metrics — Fragments Learning Machine (CONCEPT_LONG §11)

Stand: nach allen Serienläufen auf der RTX-4090 (Ollama `qwen2.5-coder-local:latest`
als 7B-Default, `qwen3-coder-30b-a3b:latest` Eskalation, `qwen3-embedding:0.6b`
für Retrieval/Router). Detailliertes JSON: `METRICS.json`.

## Corpus-Läufe (pass-at-1 & Verwandte)

| Lauf | pass_rate | pass@1 | reframe | mem_hit | avg_s | total_s | Bemerkung |
|---|---|---|---|---|---|---|---|
| `final_escalated` (Basis 5, 7B+30B) | 1.00 | 0.40 | 0.20 | 0.00 | 21.4 | 107.2 | semver einmal via 7B direkt |
| `transfer_speckeys2` (warm, Spec-Keys) | 1.00 | 1.00 | 0.00 | 1.00 | 3.98 | 19.9 | alle trans. via Memory |
| `abl_full` (kalt, Kontrolle) | 0.80 | 0.60 | 0.40 | 0.00 | 9.3 | 46.6 | semver rejected |
| `abl_no_proof` | 0.80 | 0.80 | 0.40 | 0.00 | 7.7 | 38.6 | |
| `abl_no_decay` | 0.60 | 0.40 | 0.40 | 0.00 | 10.9 | 54.7 | |
| `abl_no_negatives` | 1.00 | 0.20 | 0.00 | 0.00 | 6.5 | 32.5 | semver att=1 |
| `abl_no_speckeys` | 0.80 | 0.20 | 0.20 | 0.00 | 8.4 | 42.2 | |

Ablationen: Einzelstichproben (n=5), explorativ; Multiseed-Lauf in
`abl_seeded_*.json` (3 Samen/Konfiguration) für Attributions-Signale.

## Kernkennzahlen

- **proof_share** = 1.0 (6/6 gespeicherte Basis-Einträge testbestätigt;
  inkl. Transfer-Memory 10/11 = 0.91, 1 rejected).
- **repetition_rate** = 1.0 im vollen Speicher (alle 10 Spec-Keys vorhanden);
  0.6 bei Basis-nur-Speicher (6 bekannte Bausteine von 10 Corpus-Tasks).
- **retrieval_precision@1** (10 gelabelte Query→Baustein-Zuordnungen,
  Base-only-Memory):

| Modus | precision@1 | Themes |
|---|---:|---:|
| Router aus (BM25 + dense global) | 1.0 (10/10) | – |
| Router an (Zentroid-Sub-Index + Fallback) | 1.0 (10/10) | 6 |

  - Transfer sichtbar: `xget` (dotted-path-lookup) trifft `json-path-lookup`
    (Kanonik-Cosine 0.765 ≥ 0.72), `mru` trifft `cache-eviction` exakt.
  - Der Router differenziert noch nicht (gilt erst, wenn die Anisotropie bei
    größerer Memory laut wird — vgl. §4.5); beides misst 1.0 Zufriedenheit.

## Definitionen (übereinstimmend mit §11)

- `pass@1`: Verifier grün beim 1. Versuch (ohne Eskalation).
- `pass_rate`: Anteil bestätigter Tasks (`confirmed`).
- `reframe_rate`: Anteil Tasks mit Reframe-Operator.
- `memory_hit_rate`: Anteil Tasks, die als Memory-Hit endeten.
- `proof_share`: `confirmed / total` in QMem (Test-Beweis, nicht Similarity).
- `repetition_rate`: Anteil der Corpus-Spec-Keys, die bereits im Memory liegen.
- `retrieval_precision@1`: top-1 Kanonik-Match embedding-nah (≥0.72) an der
  Gold-Baustein-Kanonik.
