# Konzept: Fragebasiertes Spezialisten-System (lange Fassung)

**Arbeitstitel:** *Fragmente* (Platzhalter)
**Stand:** 2026-12-05
**Status:** Konzept, nicht implementiert

---

## 0. Kurzfassung

Ein lokales System, das Programmieraufgaben löst, indem es sich **Fragen stellt**, Hypothesen bildet, diese an der Realität (Tests, Compiler, Lint) prüft und so lange korrigiert, bis sie standhalten. Die verknüpften Fragen bilden ein **Fragegedächtnis** — kein Vektor aus Wissen, sondern ein Vektor aus Fragen, deren Payload Antwort und Vorgehen ist.

Das Substrat ist ein **MoE-Modell** (Qwen3-Coder-30B-A3B), dessen sparse Aktivierung als natürliche Struktur für das Fragegedächtnis dient. Spezialisierung erfolgt über **LoRA-Adapter auf einem Shared Base**, nicht über N getrennte Modelle. Ein **Router** wählt den Experten, ein **Verifier** liefert den Realitätsbezug, ein **Konsolidierungsprozess** hält das Gedächtnis scharf.

---

## 1. Ausgangspunkt: die Selbstbeobachtung

Das Konzept stammt nicht aus der Literatur, sondern aus einer Beobachtung des eigenen Lernens:

> Ich lerne, indem ich mir Fragen stelle und Hypothesen bilde, während ich Aufgaben löse. Ich verknüpfe Frage, Antwort und Vorgehen. Die Erkenntnisse prüfe ich direkt an der Realität, mit Tests. Scheitern sie, korrigiere ich, bis es funktioniert. Funktioniert es gar nicht, beginnt die Schleife von vorne.

Das ist die Struktur des Konzepts. Die Literatur liefert die Bausteine, die Selbstbeobachtung liefert die Reihenfolge und die Verbindungen.

---

## 2. Thesen

**Ein System, das Wissen in Form von Fragen speichert, dessen Konfidenz aus Testergebnissen *zusätzlich zur* Ähnlichkeit stammt und dessen Gedächtnis Evidenz statt Bestätigung akkumuliert, lernt anders als ein Retrieval-System — näher an der Art, wie Menschen beim Lösen von Aufgaben lernen.**

Fünf Behauptungen, die das Konzept testbar machen:

**These 0 — Wiederholungs-These (Basisrate).** Die Arbeit ist repetitiv, aber auf Bausteinebene, nicht auf Aufgabenebene: die Aufgabe ist neu, ihre Bestandteile nicht. *Messung:* Anteil der Aufgaben, die sich in mindestens einen bekannten Baustein zerlegen lassen. *Ohne diese Messung ist alles andere gegenstandslos.*

**These 1 — Verteilungs-These** (ersetzt die frühere Symmetrie-These). Ein Bi-Encoder bildet Query und Dokument per Konstruktion in denselben Raum; „zwei Räume" war falsch. Die reale Asymmetrie ist die Rollen-/Längen-Differenz (Frage vs. Antwort). Wenn Keys Fragen sind, wird diese Differenz *kleiner* — nicht null. *Messung:* Retrieval-Precision@5 gegen eine Dokument-RAG-Baseline.

**These 2 — Bewährungs-These** (neu gefasst). Ähnlichkeit beantwortet „welchen Eintrag hole ich?", Testergebnisse beantworten „stimmt die Antwort?". Das eine ersetzt das andere nicht — man braucht beides. Konfidenz aus Tests ist ein *zusätzliches* Signal. *Messung:* Retrieval mit/ohne Test-Konfidenz.

**These 3 — Konsolidierungs-These.** Ein Gedächtnis mit Decay und Cluster-Beförderung schlägt ein rein akkumulierendes Gedächtnis, weil Vergessen die verbleibenden Verknüpfungen stärkt. *Messung:* mit/ohne Decay.

**These 4 — Nicht-Bestätigungs-These.** Werden auch widerlegte Hypothesen gespeichert, sinkt die Wiederholung falscher Antworten. *Messung:* Anteil wiederholter Fehler mit/ohne Negativarchiv.

Diese fünf Sätze sind die Hypothese. Alles andere ist Implementierung.

---

## 3. Architektur im Überblick

```
                    ┌──────────────────────────┐
   Aufgabe  ───────►│  Reasoner (MoE, 30B)     │
                    │  → Frage → Hypothese     │
                    └────────────┬─────────────┘
                                 │
                    ┌────────────▼─────────────┐
                    │  Fragegedächtnis (Q-Mem) │  Vektor auf FRAGE
                    │  Frage → Antwort         │  Payload: Antwort + Vorgehen
                    │        + Vorgehen        │  Konfidenz aus Bewährung
                    └────────────┬─────────────┘
                                 │  (Miss → Fallback)
                    ┌────────────▼─────────────┐
                    │  Spezialist (LoRA)       │  Router: Embedding-Centroid
                    │  + Shared Base           │  Konfidenz < Schwelle → Base
                    └────────────┬─────────────┘
                                 │
                    ┌────────────▼─────────────┐
                    │  Verifier                │  Tests / Lint / Compiler
                    └────────────┬─────────────┘
                                 │
              ┌──────────────────┴──────────────────┐
              │  grün                                │  rot
              ▼                                      ▼
    Konsolidierung: Link befördern          Reframe-Operator
    (Bewährung +1, Cluster)                 (Frage ändern, nicht wiederholen)
                                                 │
                                                 └──► zurück zum Reasoner
```

---

## 4. Baustein A — Das Fragegedächtnis

### 4.1 Inversion

Klassisches RAG: Dokument embedden, Query matchen. Beide liegen im selben Vektorraum — die Asymmetrie ist nicht „zwei Räume", sondern die Rollen-/Längen-Differenz: eine kurze Frage trifft eine lange Antwort, die die Frage nicht enthält.

Hier: **Frage embedden, Frage matchen.** Die Verteilung von Key und Query ist gleich; die Differenz wird kleiner, nicht null. Die Payload ist die Antwort.

**Speichereinheit.** Die Wiederholung liegt nicht auf Aufgabenebene, sondern auf Bausteinebene. Ein Eintrag ist deshalb eine Frage auf der Granularität dessen, was sich wiederholt — nicht die ganze Aufgabe. Die „Verkleidung" einer Aufgabe ist genau die Paraphrase; das Abstreifen der Verkleidung (Kanonicalisierung) ist der eigentliche Retrieval-Schritt, keine Fußnote.

### 4.2 Schema

```json
{
  "q_id": "q_0142",
  "question": "Wie rendere ich ein Lazy-Loading-Bild in Jetpack Compose?",
  "canonical": "compose lazy image loading",
  "hypothesis": "AsyncImage mit SubcomposeAsyncImage löst das Flackern",
  "answer": "SubcomposeAsyncImage mit ...",
  "approach": ["1. Compose-Version prüfen", "2. AsyncImage nutzen", "3. Mit Test absichern"],
  "verifier": "test",
  "source": "exp-A | user | web",
  "n_bestaetigt": 12,
  "n_widerlegt": 1,
  "world_version": "compose-1.7",
  "ts": "2026-12-05T15:00:00Z"
}
```

Der Vektor geht auf `canonical`, nicht auf `question`. `n_bestaetigt` und `n_widerlegt` sind getrennte Felder: ein nie getesteter Eintrag (0/0) ist nicht dasselbe wie ein widerlegter (0/n).

### 4.3 Zwei Stores

| Store | Inhalt | Verfall |
|---|---|---|
| **QA-Pairs** | deklaratives Wissen (`answer`) | schnell |
| **Traces** | prozedurales Vorgehen (`approach`) | langsam, übertragbar |

Das `approach`-Feld ist der wertvollere Teil. Deklaratives Wissen veraltet, prozedurales ist stabil.

### 4.4 Konsolidierung

Ein eigener Prozess, kein Nebeneffekt:

1. Cluster bilden (Paraphrasen-Schwelle) → kanonische Frage
2. `n_bestaetigt` erhöhen bzw. `n_widerlegt` belasten
3. Nur **widerlegte** degradieren — nie getestete (0/0) behalten
4. Vergessene löschen (nach Zeit + fehlender Nutzung)

**Unbestätigt ist nicht falsch.** Ein nie getesteter Eintrag und ein widerlegter liegen in verschiedenen Kategorien. Ohne diese Trennung löscht die Konsolidierung korrektes, aber selten abgerufenes Wissen — derselbe Fehler wie „inaktiv ≠ entbehrlich" beim Pruning.

Vergessen ist funktional, kein Defekt. Ohne Decay ertrinkt das Gedächtnis im eigenen Rauschen.

### 4.5 Themenpartition und Präzision

Gegen Vektorunschärfe hilft thematische Partitionierung nur teilweise. Drei Ursachen:

1. **Anisotropie** — Embeddings belegen einen schmalen Kegel, alle Ähnlichkeiten liegen zwischen 0,6 und 0,9. Trennschärfe ist eingebaut niedrig.
2. **Themen-Kontamination** — eine Compose-Frage matcht eine Performance-Antwort.
3. **Paraphrasen-Kollision** — zwei verschiedene Fragen, fast gleicher Vektor.

Partitionierung löst nur (2). Gegen (1) und (3) helfen:

| Maßnahme | Wirkung |
|---|---|
| Cross-Encoder-Rerank (bge-reranker-v2-m3) | größter Präzisionsgewinn; Embedding nur noch für Recall |
| Eigene Embeddings feinabstimmen | der eigene Raum statt generischer Raum |
| Hybrid (BM25 + Dense) mit RRF | exakte Bezeichner, Fehlermeldungen, API-Namen |
| Kanonische Frage als Hash-Key | exakter Treffer ohne Vektor |
| Metadata-Filter (`world_version`, `verifier`) | harte Constraints statt Ähnlichkeit |

**Die Partition fällt als Nebenprodukt der Konsolidierung an:** Cluster sind Themen. Kein separater Partitionierungs-Schritt nötig.

Retrieval-Kette:

```
Frage
 ├─ kanonische Frage? ── exakter Lookup (Hash) ──► Treffer
 └─ nein
     ├─ L1-Router (Thema) ── Konfidenz < Schwelle ──► globaler Index
     ├─ Sub-Index (Thema)
     ├─ Dense top-50 + BM25 top-50 → RRF-Fusion
     ├─ Cross-Encoder-Rerank → top-5
     └─ Verifier
```

Fallstricke: Router wird zum Ceiling (Fallback globaler Index nötig), zu viele Partitionen → jede zu klein (ab ~20 Themen Hierarchie), Partitionen driften (mitwandern bei Konsolidierung), Overlapping Topics (Multi-Assignment statt harter Trennung).

**Reihenfolge nach Wirkung:** Reranker → eigene Embeddings → Hybrid + kanonischer Lookup → Themenpartition.

---

## 5. Baustein B — Die Lernschleife

```
1. FRAGE      Reasoner erzeugt eine falsifizierbare Frage
2. HYPOTHESE  Reasoner formuliert eine prüfbare Hypothese
3. RETRIEVAL  Fragegedächtnis liefert Antwort + Vorgehen (oder Miss)
4. TEST       Verifier prüft gegen Realität
5. KORREKTUR  bei Rot: inkrementelle Korrektur, bis grün
6. REFRAME    bei Totalversagen: FRAGE ÄNDERN, nicht wiederholen
7. KONSOLID.  bei Grün: Link befördern, Cluster aktualisieren
```

Schritt 6 ist der, den Systeme überspringen. Modelle beißen sich fest; ein Retry-Operator ohne Reframe-Operator ist ein Hamsterrad.

**Reframe-Operator (Schritt 6) — konkret:**

1. Wurde die Frage im Cluster schon gestellt? → nicht wiederholen.
2. Welche Hypothese wurde widerlegt? → aus dem Negativarchiv laden.
3. Frage entlang der Achse umformulieren, auf der der Test rot war (API, Version, Datentyp, Annahme).
4. Die neue Frage muss sich von der alten durch **ein** prüfbares Element unterscheiden.

Ohne Negativarchiv ist Schritt 6 blind; ohne Cluster-Guard wiederholt er sich.

---

## 6. Baustein C — Spezialisten

### 6.1 LoRA statt N Modelle

Ein Shared Base, mehrere LoRA-Adapter (rank 8–16). Hot-Swap. Fallback auf das Base-Modell ist eingebaut.

### 6.2 Router

Kein LLM. Embedding-Ähnlichkeit zu Kategorien-Centroids + Schwellwert. `qwen3-embedding:0.6b` genügt. Deterministisch, billig, fehlbar auf eine harte Art — mit Fallback statt still.

### 6.3 Anpassung am Substrat

Adapter auf **Attention/Shared-Layer**, nicht auf die gerouteten Experten. Die Experten sind bereits spezialisiert und wandern in den Cache.

---

## 7. Baustein D — Das Substrat

### 7.1 Modell

**Qwen3-Coder-30B-A3B** (30B total, 3B aktiv, 128 Experten, 8 aktiv pro Token).

Auf dem 4090 (24 GB) passt Q5_K_M (~20 GB) vollständig in VRAM. Expert-Streaming entfällt, PCIe wird irrelevant. Realistische Geschwindigkeit: 40–70 tok/s.

### 7.2 Aktivierungssparsity

Die sparse Aktivierung des MoE ist die natürliche Struktur für das Fragegedächtnis. Zusätzlich:

1. ReLU statt GELU → 50–90 % Nullen
2. Fine-grained MoE → feinere Muster
3. Mixture-of-Depths → Sparsity in Tiefe
4. Aktivierungs-Logging pro Token → empirische Grundlage

### 7.3 Offloading (nur Laptop)

Auf dem Laptop (4 GB VRAM) heiße Experten in VRAM, Rest im RAM. PCIe 4.0 x8 ≈ 16 GB/s → ~15 tok/s Ceiling, mit Hot-Set-Cache 20–30 tok/s. Auf dem Server überflüssig.

---

## 8. Baustein E — Kompression & Betrieb

Reihenfolge nach Wirkung:

1. Quantisierung (Q5 → Q4)
2. Speculative Decoding (0.5B Draft)
3. KV-/Prompt-Caching
4. Kontext klein halten (2–4k)
5. Distillation Teacher → Student
6. Experten-Pruning (ganze Experten, Wanda-Score, Recovery)

Experten-Pruning ist die saubere Version der ursprünglichen Pruning-Idee: keine GPU-unfreundliche Sparse-Maske, Wichtigkeitssignale kommen vom Router.

---

## 9. Datenmodell

```
~/.fragmente/
  qmem/
    qa_pairs.jsonl        # deklaratives Wissen
    traces.jsonl          # prozedurales Vorgehen
    negativ.jsonl         # widerlegte Hypothesen (Negativarchiv)
    clusters.json         # Paraphrasen-Cluster
  corpus/
    train.jsonl           # 60 %
    valid.jsonl           # 20 %, für Policy-Wahl (Abbruchschwelle, Cluster-Schwelle)
    test.jsonl            # 20 %, nie angefasst bis zur Endauswertung
  adapters/
    <kategorie>/          # LoRA pro Spezialist
  logs/
    activations.jsonl     # pro Token, welche Einheiten feuern
    inference_log.jsonl   # Task, Frage, Antwort, Verifier, n_bestaetigt/n_widerlegt
  eval/
    baseline.json         # die Zahlen, gegen die alles gemessen wird
```

---

## 10. Roadmap

| Phase | Inhalt | Ergebnis |
|---|---|---|
| **0** | Korpus: 100–300 echte Tasks, 20 % Held-out | Trainingsdaten |
| **1** | Baseline: Qwen3-Coder-30B-A3B Q5, Router, Metriken | Referenzzahlen |
| **2** | Fragegedächtnis: Schema, Retrieval, Konsolidierung | Q-Mem v1 |
| **3** | Lernschleife: Hypothese, Verifier, Reframe | geschlossener Loop |
| **4** | Spezialisten: LoRA + Router + Fallback | Experten |
| **5** | Kompression: Q4, Speculative Decoding, optional Pruning | schneller Betrieb |

**Ablationen (Pflicht, nicht optional):**

| Abblation | Prüft |
|---|---|
| Dokument-RAG statt Frage-RAG | These 1 (Verteilung) |
| Similarity-Konfidenz statt Test-Konfidenz | These 2 (Bewährung) |
| mit/ohne Decay | These 3 (Konsolidierung) |
| mit/ohne Negativarchiv | These 4 (Nicht-Bestätigung) |
| Aufgabe statt Baustein als Speichereinheit | These 0 (Basisrate) |

Ohne diese Kontrollen ist jede „Verbesserung" nicht attribuierbar.

**Experiment A** (Spezialisten) und **Experiment B** (Fragegedächtnis) laufen parallel und verkoppeln sich: B erzeugt den Korpus für A.

---

## 11. Messgrößen

| Größe | Definition |
|---|---|
| `pass@1` | Verifier grün beim ersten Versuch |
| `wiederholungsrate` | Anteil der Aufgaben, die sich in bekannte Bausteine zerlegen lassen (These 0) |
| `retrieval_precision@k` | Anteil relevanter Fragen unter den Top-k |
| `bewährung` | Anteil der Links, die unter Test bestanden haben |
| `reframe_rate` | Anteil der Aufgaben, die einen Reframe brauchten |
| `latenz` | Sekunden pro Aufgabe, gegen `maximum_allowed_time` |
| `tok_s` | Durchsatz, gegen Baseline |

Die Baseline aus Phase 1 ist die einzige Referenz. Ohne sie ist jede „Verbesserung" Rauschen.

---

## 12. Risiken und Gegenmaßnahmen

| Risiko | Gegenmaßnahme |
|---|---|
| **Inaktiv ≠ entbehrlich** (Pruning) | Held-out + General-Regression, nie zum Prunen |
| **Coverage-Lücke** (Q-Mem) | Fallback auf Base/Web, Miss explizit machen |
| **Paraphrasen-Explosion** | Cluster + kanonische Frage |
| **Veralterung** | `world_version` + Provenance |
| **Falsche gespeicherte Antworten** | Verifier-Kanal ist Pflicht, nicht Kür |
| **Plan-Execution-Mismatch** | Rückkanal mit Fehler-Trace, nicht Originaltask |
| **Kein billiger Verifier** (offenes Design) | harte Grenze — hier kein Geschmack |
| **Sparsity ≠ Speed** | nur strukturierte (Experten, Layer) |
| **Modellwahl veraltet** | `world_version` pro Antwort |
| **Reward Hacking** (Agent schreibt eigene Tests) | Verifier unabhängig vom Code-Erzeuger |
| **Self-Distillation** (Korpus aus derselben Schleife) | Test-Split + menschliche Stichprobe |
| **Zwei Modelle, ein 24-GB-Budget** | ein Modell für beide Rollen oder kleiner Reasoner |

---

## 13. Hardware

| | Laptop | 4090-Server |
|---|---|---|
| GPU | RTX 500 Ada, 4 GB | RTX 4090, 24 GB |
| Modell | Qwen3-Coder-30B-A3B Q4 + Offloading | Qwen3-Coder-30B-A3B Q5, voll in VRAM |
| Speed | 8–12 tok/s | 40–70 tok/s |
| RAM | 30 GB, 6,7 frei, 4,3 im Swap | Server-typisch |
| Tooling | llama.cpp + `--n-cpu-moe` | llama.cpp CUDA, QLoRA |

Der Server ist der eigentliche Unlock. Der Laptop bleibt für Betrieb und Fallback.

---

## 14. Offene Fragen

1. **Persistenter Aktivierungs-State.** Kein LLM hat zeitlich kohärente Muster. Eine rekurrente oder top-down Komponente wäre der architektonisch interessanteste Schritt — und offen.
2. **Geschmack ohne Verifier.** Wo kein Test existiert, hat das System kein Werturteil. Das ist eine harte Grenze, kein Implementierungsdetail.
3. **Konsolidierungs-Kennzahl.** Wann ist ein Link „reif"? Schwellwert empirisch bestimmen.
4. **Introspektion als Spec.** Sie ist ein verlustbehafteter Bericht. Bauen, dann prüfen, ob es *funktioniert* — nicht, ob es sich richtig anfühlt.
5. **Unabhängigkeit des Verifiers.** Wer Tests und Code aus derselben Hand erzeugt, erzeugt Reward Hacking. Offen, wie ein unabhängiger Verifier im lokalen Betrieb aussieht.
6. **Self-Distillation.** Wenn das Fragegedächtnis den Korpus für die Spezialisten erzeugt, ist der Korpus selbstbezüglich. Gegenmittel (Test-Split, menschliche Stichprobe) sind benannt, nicht umgesetzt.

---

## 15. Herkunft und kanonische Bausteine

Rohprotokolle (Ideen aus dem Gespräch vom 2026-12-05):

- **#1689** — Reasoner/Coder-Split mit Verifikator
- **#1690** — Spezialisten-Programm: Task-Suite + Distillation + strukturiertes Pruning
- **#1691** — MoE-Expert-Offloading, Question-Indexed RAG, 4090-Server
- **#1692** — Dynamische, feinkörnige Aktivierungssparsity

Kanonische Bausteine (NOTE-Einträge in GUPPI):

| ID | Baustein | Konzeptbezug |
|---|---|---|
| #1694 | Question-Indexed RAG | §4 |
| #1695 | MoE-Expert-Offloading | §7.3 |
| #1696 | Vektorunschärfe | §4.5 |
| #1697 | Aktivierungssparsity | §7.2 |
| #1698 | Plan/Execute-Split | §5 |
| #1699 | Strukturiertes Pruning | §8 |
| #1700 | Lernschleife | §5 |
| #1701 | Modellwahl (Recherche) | §13 |

**#1693** ist der Zeiger auf dieses Dokument, **#1701** der Recherche-Anhang.

Die verbindende Achse ist die Selbstbeobachtung aus Abschnitt 1.

**Hinweis:** Alle Zahlen in diesem Dokument (tok/s, GB, Trefferquoten, Preise, Indizes) sind zum Stand 2026-12-05 unverifiziert, sofern nicht anders vermerkt. Vor jeder Nutzung erneut prüfen.