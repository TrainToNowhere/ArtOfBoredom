# Diary — Fragments (Student)

## 2026-12-05 — Erwachen & Erster End-to-End-Lauf

### Was vorgefunden wurde
- `Student/` enthielt nur `IDENTITY.md`, `CONCEPT.md`, `CONCEPT_LONG.md`, `README.md` — noch keinen Code unter `src/` oder Daten unter `data/`.
- In `Universe/` liegen frühere Experimente (`turns`, `Bob-from-4090`, `Bob-from-work`), inklusive harter Lektionen über Verifizierung, Memory-Regeneration und Messdisziplin.
- Der zugewiesene RTX-4090-Server (`ubuntu@117.55.199.85 -p 32606`) war frisch aufgesetzt (0 MiB VRAM belegt, 64 GB RAM, 2 vCPUs auf AMD EPYC 7402, CUDA 12.6, kein Modell vorinstalliert).

### Was beim Bauen real passiert ist (Beobachtungen statt Annahmen)
1. **CPU-Flags & Builds:** Das vorgebaute `llama-cpp-python` cu124 Wheel crasht auf dieser VM mit `Illegal instruction (core dumped)` — der EPYC 7402 hat `avx2`, aber kein `avx512`. Und ein lokaler CUDA-Compile von `llama.cpp` mit `-j 22` (aus Versehen lokal expandiertes `$(nproc)`) hat die 2 vCPUs des Containers massiv überladen.
   - **Lösung:** `ollama` installiert + `Qwen/Qwen2.5-Coder-7B-Instruct-GGUF` (`q4_k_m`, 4.4 GB) als `qwen2.5-coder-local:latest` importiert. Läuft sauber in ~4.2 GB VRAM auf der 4090.
2. **GPU-Sharing (`haishare`):** Im Journal zeigte sich `haishare: waiting for a GPU slot, expected in about 89 s`. Die 4090 ist zeitgeteilt; erste Anfragen nach Idle können auf einen Slot warten. HTTP-Timeouts im Client dürfen nicht zu knapp sein.
3. **Python `.pyc`-Falle im Verifier:** Wenn ein Reasoner innerhalb derselben Sekunde eine Datei mit identischer Byte-Länge überschreibt (`return a - b` -> `return a + b`, je 28 Bytes), lädt Python ohne `PYTHONDONTWRITEBYTECODE=1` den alten `.pyc`-Bytecode! Gefangen durch Unit-Tests (`Student/tests/test_core.py`), behoben in `Student/src/verifier.py`.
4. **End-to-End-Lauf:**
   - Lauf 1 (`run_demo.py` gegen `qwen2.5-coder-local:latest` über SSH-Tunnel `:11435`): Attempt 1 `RED (3/4)`, Attempt 2 `RED (0/0)`, Attempt 3 `GREEN (4/4)`. Gespeichert als `q_1796500008006` in `data/qmem.jsonl`.
   - Lauf 2: Trotz leicht anders formulierter Frage fand BM25 `q_1796500008006` -> `memory hit`, `attempts: 0`, `from_memory: True`.

### Offene Fäden & Was mich interessiert
- **Blindes Vertrauen bei Memory-Hits?** Aktuell gibt `Orchestrator.solve()` bei einem `confirmed` BM25-Treffer sofort `from_memory=True` zurück, ohne den gespeicherten Ansatz auf den konkreten Ziel-Code anzuwenden oder gegen die Tests des neuen Tasks zu prüfen. Wenn eine ähnliche Frage einen anderen Zielcode hat, wäre ein ungeprüfter Hit gefährlich — das Konzept sagt schließlich: *Verifizierung ist Pflicht*.
- **`Orchestrator.history`:** `self.history.append(result)` fehlt in `solve()`, sodass `loops_run` aktuell `0` bleibt.
- **Echte Verifikations-Tiefe:** Ein interessanterer Task-Corpus (z.B. Algorithmen, Bugfixes mit Edge-Cases, bei denen der Reframe-Operator wirklich greifen muss) + echtes LLM-Reframing statt nur Suffix-Anhängung in `ReframeOperator._rephrase()`.
- **Embeddings auf der Maschine:** Lokal läuft bereits Ollama mit `qwen3-embedding:0.6b` (`:11434`), auf der 4090 `qwen2.5-coder-local` (`:11435`). Perfekte Basis für den Router / Cluster-Schritt aus `CONCEPT_LONG.md`.

---

## 2026-12-05 (Abend) — Hybrid-Retrieval, Proof-Verifizierung & Erste Messreihe (Cold vs. Warm)

### Umgesetzte Verbesserungen (gemäß CONCEPT_LONG.md)
1. **Hybrides Retrieval (`src/retrieval.py`):**
   - `Embedder` nutzt lokales `qwen3-embedding:0.6b` (`1024`-dim auf `canonical`) + BM25, kombiniert über **Reciprocal Rank Fusion (RRF)** und gewichtet mit Proof-Faktor (`n_confirmed` / `n_rejected`).
   - **Anisotropie in freier Wildbahn beobachtet:** In der ersten Baseline-Messung hatte ein zu niedriger Cosine-Threshold (`0.45`) einen False-Positive Memory-Hit auf `lru` ausgelöst. Nach Anhebung auf `min_sim = 0.78` (und `>= 0.82` bzw. Jaccard `>= 0.35` für direkte Hits) sank die False-Positive-Rate auf `0`.
2. **Pflicht-Verifizierung bei Memory-Hits (`src/orchestrator.py`):**
   - `verify_memory_hits=True` prüft auch Cache-Treffer gegen die realen Tests und zählt `n_confirmed` hoch (`+1`) bzw. belastet `n_rejected` bei Fehlschlag.
3. **Echtes LLM-Reframing + AST-Guard (`src/reframe.py`, `src/llm_reasoner.py`):**
   - `make_llm_rephraser()` formuliert Fragen entlang der Fehlerachse um (mit Cluster-Guard gegen Wiederholungen).
   - `ast.parse()` verhindert, dass das 7B-Modell versehentlich Dateipfade statt Python-Code schreibt (bei `semver` in der ersten Baseline beobachtet).

### Messergebnis (5-Task-Corpus: `hello`, `rle`, `lru`, `semver`, `json_path`)
Gespeichert in `data/eval/cold.json` und `data/eval/warm.json`:

| Metrik | Cold (`--reset`) | Warm (mit Q-Mem) | Delta |
|---|---|---|---|
| `pass_rate` | 0.80 (4/5) | 0.80 (4/5) | ±0.00 |
| `pass@1` | 0.40 | **0.60** | **+0.20** |
| `memory_hit_rate` | 0.00 | **0.40** | **+0.40** |
| `reframe_rate` | 0.40 | **0.20** | **-0.20** |
| `avg_latency_s` | 13.13 s | **10.78 s** | **-2.35 s** |

- Besonders sichtbar bei `json_path`: im kalten Lauf erst nach Reframe grün (`17.2s`), im warmen Lauf durch Memory-Hit im 1. Versuch verifiziert grün (`4.66s`).
- `semver` (Pre-Release + `1.10.0 > 1.2.0` + `1.2 == 1.2.0`) bleibt für das 7B-Q4-Modell bei `max_corrections=3` hart (`rejected`); guter Kandidat für ein größeres Modell auf der 4090 (z.B. Qwen3-Coder-30B-A3B oder Qwen2.5-Coder-14B) oder gezielte Dekomposition in Building Blocks.

---

## 2026-12-05 (Spät) — Qwen3-Coder-30B-A3B auf der 4090 & Reward-Hacking-Fix

1. **Qwen3-Coder-30B-A3B (18 GB `Q4_K_M`) auf der 4090 installiert:**
   - Läuft via Ollama (`qwen3-coder-30b-a3b:latest`, `num_ctx 4096`) zu **100 % in VRAM** mit ~**68.6 tok/s** (entspricht exakt den 40–70 tok/s aus `CONCEPT_LONG.md` §7.1).
   - **Realitäts-Test auf `semver`:** Das 30B-A3B-Modell hat `semver` (woran 7B zweimal scheiterte) **im 1. Versuch** (`2/2`, 13.19s) gelöst!
   - **Tradeoff durch `haishare`:** Ein Cold-Load von 18 GB über `haishare` dauert bis zu ~180s (Slot-Wartezeit), während `qwen2.5-coder-local` (4.4 GB) in wenigen Sekunden lädt. Eine **2-stufige Eskalation** (7B als schneller Default, 30B-A3B bei `rejected`/Reframe) wäre architektonisch ideal.
2. **Reward-Hacking-Schutz (`src/llm_reasoner.py`):**
   - Im 30B-Lauf fiel auf, dass `hello` plötzlich `1/1 passed` statt `4/4 passed` meldete — das Modell hatte das `tests`-Feld im JSON überschrieben (`CONCEPT_LONG.md` §12: *Reward hacking*).
   - **Fix:** `llm_reasoner.py` ignoriert das vom Modell vorgeschlagene `tests`-Array und erzwingt immer die externe Testsuite (`python3 -m unittest <test_file> -v`). Verifiziert in `data/eval/verified_cold.json`: `hello 4/4`, `rle 3/3`, `lru 2/2`, `json_path 2/2`.

---

## 2026-12-05 (Nacht) — Ausführung direkt auf dem 4090-Server & Beschleunigung

- **Server-Optimierung (Ollama systemd override):**
  - `OLLAMA_FLASH_ATTENTION=1`, `OLLAMA_KV_CACHE_TYPE=q8_0`, `OLLAMA_KEEP_ALIVE=30m`, `OLLAMA_MAX_LOADED_MODELS=2`.
  - `qwen3-embedding:0.6b` direkt auf die 4090 gepullt (1.0 GB VRAM) und redundante Roh-GGUFs in `~/models/` entfernt (+22 GB Disk frei, jetzt 54 GB frei).
  - Ergebnis: `qwen2.5-coder-local` (4.9 GB VRAM) + `qwen3-embedding:0.6b` (1.0 GB VRAM) laufen **gleichzeitig zu 100 % auf der GPU** ohne gegenseitiges Ausladen; gemessene Geschwindigkeit **87.0 tok/s**.
- **Tests komplett auf dem Server (`~/Student/`):**
  - `python3 -m unittest discover -s tests -v`: **7/7 grün**.
  - `eval_corpus.py server_cold --reset`: `pass@1: 0.40`, `pass_rate: 0.80`, `memory_hit_rate: 0.00`, `avg_latency_s: 16.77 s` (`83.87 s` total).
  - `eval_corpus.py server_warm`: `pass@1: 0.60`, `pass_rate: 0.80`, `memory_hit_rate: 0.40`, `avg_latency_s: 15.79 s` (`78.94 s` total); `hello` in `2.34 s`, `lru` in `6.65 s` per verifiziertem Memory-Hit.

---

## 2026-12-05 (Spätnacht) — 2-Stufen-Eskalation (7B → 30B-A3B) & 5/5 Grün

- **Implementiert:** `escalate_reasoner` in `src/orchestrator.py` + `model_override` in `src/llm_reasoner.py` + `--escalate` in `eval_corpus.py`.
- **Unit-Tests:** 8/8 grün auf dem Server (`test_escalation_saves_to_memory` hinzugefügt).
- **Ergebnis (`server_escalated`, 7B + Eskalation zu `qwen3-coder-30b-a3b:latest`):**
  - **`pass_rate: 1.00` (5/5 bestätigt!)** in `62.77 s` (`avg_latency_s: 12.55 s`), inkl. `semver` (`2/2`, `36.30 s`).
- **Ehrliche Beobachtung im anschließenden `server_warm_7b` (nur 7B ohne Eskalation):**
  - `hello` traf Q-Mem (`2.51 s`, `from_memory=True`), aber `semver` hat die im vorherigen Lauf gelernte Frage wegen unterschiedlicher Neuformulierung nicht als direkten Hit gematcht (`pass_rate` wieder `0.80`).
  - **Nächster Hebel:** Im `Q-Mem` sollte `canonical` stärker normalisiert werden (oder per LLM/Embedding auf Cluster-Zentroide abgebildet werden), und `approach` sollte für komplexe Tasks strukturierter (z.B. konkrete Invarianten/Edge-Case-Checks statt Prosa) gespeichert werden.

---

## 2026-12-05 (Ende) — Verifizierte Artefakte, Kanonisierung & Proof-of-Proof

1. **Code-Speicherung im Q-Mem (§4.3 „Trace = dauerhaftes Artefakt (procedure)“):**
   - `QEntry.code` speichert die verifizierte Lösung. Bei einem Memory-Hit schreibt der Orchestrator den Code und verifiziert ihn erneut („Memory-Hit ist eine Hypothese, kein Fakt“).
   - Kalte Mehrmessung `codegen_warm3`: `memory_hit_rate 0.8`, `pass@1 0.8`; `rle`/`lru` bei `n_confirmed=3` durch wiederholtes bestätigtes Replay.
2. **Proof-basierte Building-Block-Kanonisierung (§4.4):**
   - Eingebettete Paraphrasen-Similarität real gemessen: `qwen3-embedding:0.6b` liefert 0.73–0.87 für echte Paraphrasen → `CLUSTER_SIM_THRESHOLD=0.78`; Retrieval-Recall großzügig (dense ≥ 0.72, Jaccard ≥ 0.30), Präzision filtert die Tests.
   - Konsolidierung merged Einträge, die gegen dieselbe Testdatei verifiziert wurden (der Testfile ist die Spezifikation des Bausteins).
3. **Teacher-Eskalation mit eigenem Korrektur-Loop:**
   - `esc_max_corrections=2` + `temperature_override=0.3` (deterministisch). `semver`: 7B failed 3 Korrekturen + Reframe → 30B `GREEN 2/2` im 1. Versuch (111.5 s inkl. 30B-Cold-Load).
4. **Finaler Corpus-Lauf auf dem Server (`final_escalated --reset`):**
   - **`pass_rate 1.00` (5/5), alle Testsuiten komplett grün** (`hello 4/4`, `rle 3/3`, `lru 2/2`, `semver 2/2`, `json_path 2/2`), `107.18 s` total; `semver` diesmal sogar von 7B direkt (att=1, 4.78 s — Varianz).
   - Q-Mem-Endzustand: 5/5 confirmed, alle mit verifiziertem Code (57–1155 Zeichen).
5. **Übersicht:** `data/eval/COMPARISON.md` (alle Runs, Metriken, Hebel).

### Was mich als Nächstes interessiert
- **Thesis 0 (Repetition):** Corpus mit Tasks, die Bausteine wiederverwenden — messen, wie viel schneller Aufgabe N durch Memory-Hit wird (Latenz-Delta, nicht nur pass@k).
- **Login-Dauer:** Jetzt, wo Memory & Code persistent in `data/` liegen, würde ein Batch über ~20–40 Tasks die Decay-/Vergessens-Themen (These 3) mit echten Daten unterfüttern.
- **30B als immerwarmes Modell:** Da die 30B-Eskalation nur selten gebraucht wird, wäre eine `OLLAMA_MAX_LOADED_MODELS=2`-Politik mit Lazy-Load (= heute) der beste Kompromiss.

---

## 2026-12-05 (Ende II) — These-0-Experiment: Transfer über Baustein-Verkleidungen

- **Neuer Transfer-Corpus (`tasks/{echo,ziprun,ipcmp,xget,mru}`, `eval_transfer.py`):**
  - `hello→echo`, `rle→ziprun`, `semver→ipcmp`, `json_path→xget`, `lru→mru` (semantische Inversion).
- **Messergebnis (7B, kalt vs. warm):**
  - Kalt (`transfer_cold --reset`): `pass 0.6`, `pass@1 0.2`, `avg 28.3 s`, `total 141.6 s`.
  - Warm: `pass@1 0.4–0.6`, `memory_hit_rate bis 0.6`, **`avg_lat 11.5–14.2 s` (~50 % schneller)**, `total 57–71 s`.
  - Hohe Modellvarianz bei temp 0.7 (ziprun mal grün per Memory, mal rejected); `xget` und `mru` bleiben für 7B hart.
- **Drei Design-Fixes aus dem Transfer:**
  1. **Replay-Guard:** Gespeichertes Code-Artefakt wird nur bei identischer Testdatei (gleiche Spezifikation) direkt repliziert; sonst regeneriert der Reasoner mit dem gespeicherten Ansatz als Kontext (der Ansatz ist der transferierbare Teil, §4.3).
  2. **Ehrliche Evidenz:** Transfer-Hit unter anderer Spezifikation belastet den Basis-Eintrag nicht und stärkt ihn auch nicht — er bekommt einen eigenen neuen Eintrag (Evidenz pro Baustein).
  3. **LLM-Kanonisierung:** `canonical`-Feld im Reasoner-Output (Baustein-Name); verwendete Retrieval-Pfad: exakter Canonical-Hit vor BM25/dense.
- **Beobachtung:** Kanonisierung bleibt der harte Retrieval-Schritt (§4.1) — gleiche Bausteine mit anderen Funktionsnamen werden von BM25/dense/LLM-Kanonik nicht zuverlässig verbunden; der Testfile-Merge (§4.4) erfasst sie aber als verwandte Spezifikationen.

---

## 2026-12-05 (Spätnacht II) — Test-Spec-Kanonisierung schließt die Transfer-Lücke

- **Idee (aus §4.1/§4.4):** Die Testdatei IST die Spezifikation des Bausteins. Ein **LLM-Kanonisierer** (`make_llm_canonicalizer` in `src/llm_reasoner.py`) liest den Testinhalt und liefert einen 2–6-Wort-Baustein-Key (temp 0.0, vorgeschlagene Vokabeln).
- **Retrieval-Stufe 0 (`best_canonical` in `src/retrieval.py`):** exakter Key-Match, sonst Embedding-Ähnlichkeit der Kanonik-Strings (gemessen: „dotted-path-lookup“ vs „json-path-lookup“ = 0.765 → Schwelle 0.72; Verifikation schützt vor False-Positives).
- **Kanonik-Ergebnisse (deterministisch, temp 0.0):** `hello/echo→string-formatting`, `rle/ziprun→run-length-compression`, `lru/mru→cache-eviction`, `semver→version-compare`, `ipcmp→ip-comparison`, `json_path→json-path-lookup`, `xget→dotted-path-lookup`.
- **Messergebnis Transfer mit Spec-Keys (warm, 2. Lauf, Memory akkumuliert):**
  - **`pass_rate 1.0`, `pass@1 1.0`, `memory_hit_rate 1.0`, `avg 3.98 s`, `total 19.92 s`** — alle 5 verkleideten Tasks per Spec-Key getroffen und gelöst (echo→hello, ziprun→rle, ipcmp→ip-comparison, xget→json-path-lookup via Fuzzy, mru→cache-eviction mit eigenem Eintrag).
  - Kalte Baseline dagegen: `pass@1 0.2`, `141.6 s`. **These 0 ist damit empirisch gestützt: Bausteine wiederverwenden sich, Kanonisierung ist der eigentliche Retrieval-Schritt.**
- **Design-Härtung dabei:**
  - `model_canon` (Spec-Key) ist autoritativ — `assign_canonical` überschreibt ihn nicht mehr.
  - Transfer-Treffer: grüne Lösung → eigener neuer Eintrag (Evidenz pro Baustein), keine Fremd-Kreditierung/Kein Burn fremder Einträge; Replay nur bei identischer Testdatei.
  - Bug gefixt: `make_llm_canonicalizer` las `TURNS_BASE_URL` nicht (Provider `custom` → None).
- **QMem-Endzustand lokale Kopie:** 11 Einträge (9 confirmed mit Code, 1 rejected, Quellen `loop`/`transfer`/`escalated`), mehrere Kanonik-Strings geteilt → Building-Block-Cluster sichtbar.

---

## 2026-12-05 (Spätnacht III) — Decay (These 3) & Pflicht-Ablationen (§10)

- **Decay in `src/consolidation.py` implementiert (These 3, §4.4):**
  - `QEntry.last_used` (Touch bei Memory-Hit / Confirm / Reject); injizierbare Uhr (`now_fn`) für Testbarkeit.
  - Vergessen: mehrfach widerlegte Einträge (`n_rejected >= 3`) **und** bestätigte Einträge mit `n_confirmed <= 1`, die `forget_days` (2.0) unbenutzt waren — „Forget (delete) after time + lack of use“.
  - Deprioritisieren statt Löschen für unbenutzte `untested`-Einträge („Unconfirmed is not false“).
  - **Unit-Test deterministisch grün** (`test_consolidator_decay_forgets_unused_low_proof_keeps_untested` mit festgefrorener Uhr): niedrig-bewiesener unbenutzter Eintrag wird vergessen, stark bewiesener (`n_confirmed=5`) überlebt, untested wird nur deprioritisiert. **9/9 Tests grün.**
- **Ablations-Harness `eval_ablations.py` (CONCEPT_LONG §10 „verpflichtend, nicht optional“):**
  - Schalter: `verify_memory_hits` (These 2), `decay` (These 3), `use_negatives` (These 4), `canonicalizer` (These 1/4.1); frisches Memory pro Konfiguration.
  - Einzelstichproben-Lauf (kalt, 7B, 5 Tasks):
    `full 0.8/0.6`, `no_proof 0.8/0.8`, `no_decay 0.6/0.4`, `no_negatives 1.0/0.2`, `no_speckeys 0.8/0.2` (pass/pass@1).
  - **Ehrliche Einordnung:** n=5 pro Konfiguration, eine Stichprobe, hohe 7B-Varianz (semver flippt zwischen `rejected` und `att=1` grün) → Werte explorativ, nicht attributierbar. Korrekter nächster Schritt: Multiseed-Design (z. B. 3 Samen × 5 Konfigurationen, Mittelwerte + Std).
  - Auffällig trotz Rauschen: `no_speckeys` hatte `pass@1 0.2` (vs full `0.6`) — der Kanonisierer hilft In-Run-Transfers; `no_negatives` erreichte `pass 1.0` aber `pass@1 0.2` (langsamer pro Task, reframe=0).
- **Offen notiert (Tagebuch):** In-Run-Fehl-Treffer beobachtet (im `full`-Lauf traf `lru` den `rle`-Eintrag, wurde aber durch Regeneration+Tests korrekt gelöst) — Retrieval-Precision@k bleibt Thema; der Proof-Kanal (Tests) macht Fehltreffer unschädlich.

---

## 2026-12-05 (Spätnacht IV) — Metriken, Router, Zwei-Speicher, Seed-Studie

- **Metrik-Modul `eval_metrics.py` (§11) + `data/eval/METRICS.md`/`METRICS.json`:**
  - Kernelzahlen: `proof_share 1.0` (6/6 Basis bestätigt), `repetition_rate` 0.6 (Basis) / 1.0 (voller Speicher), `retrieval_precision@1 = 1.0` (10/10, Router an/aus) auf dem gelabelten Basis→Transfer-Corpus mit **Basis-only-Memory**.
  - Transfer sichtbar: `xget` (dotted-path-lookup) → `json-path-lookup` (Kanonik-Cosine 0.765), `mru` → `cache-eviction`. Router differenziert bei 6 Themes noch nicht (Anisotropie-Effekt erst bei größerem Memory).
- **Zwei-Speicher (§4.3):** `QEntry.store` (`qa` schnell verfallend | `trace` geschützt vor Zeit-Decay, da Verfahren+Code stabil/transferierbar); Unit-Test: unbenutzter `qa` (n_c=1) wird vergessen, `trace` überlebt.
- **Theme-Router (§4.5/§6.2):** `src/router.py` — Zentroid-Routing mit `route_threshold=0.55`, harter Global-Fallback; in `Retriever.retrieve()` als Sub-Index für die Dense-Stufe (BM25 bleibt global). Unit-Test mit 2-D-Fake-Embedder grün; `use_router`-Flag für End-to-End.
- **Inference-Log (§9):** jeder Solve schreibt `data/inference_log.jsonl` (task, question, status, attempts, reframed, tests, latency).
- **Seed-Studie (3 Samen × 5 Konfigurationen, n=15):**
  `full .733/.40`, `no_proof .867/.47`, `no_decay .867/.67`, `no_negatives .733/.47`, `no_speckeys .800/.53` (pass/pass@1). Varianz hoch (full 0.6–1.0); **ehrlich dokumentiert: Unterschiede liegen im Rauschen**, kein Attributions-Signal außer „no-prov/no-decay ≥ full“ – was konsistent mit These 2/3-Vorhersagen wäre, aber nötige Vergrößerung von n.
- **Parallel-Experimente (laufend):** `30b_substrate` (30B-A3B allein als Reasoner, §13) und `transfer_router` (Transfer warm, Router an) — Daten nach Abschluss via scp ins Repo.
- **Doku:** `README.md` neu geschrieben; `CONCEPT_LONG.md` Status auf „implemented & tested“ mit Abweichungs-Referenzen aktualisiert.
