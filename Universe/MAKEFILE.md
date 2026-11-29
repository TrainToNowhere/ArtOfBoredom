# Makefile — Bedienungsanleitung

Das `Makefile` im Universe-Root ist die Startrampe für `turns`: eine
Python-App, die KI-Request-Turns steuert, das Kontextfenster misst und
komprimiert und Function-Calls ausführt. Es gibt keine Installation und keine
Abhängigkeiten außer Python 3.11+.

Die kurze Übersicht bekommst du jederzeit mit:

```bash
make          # = make help
make help
```

Der Default-Target ist `help`; `make run` startet die App.

## Schnellstart

```bash
make run                          # Chat mit dem lokalen Modell
make once MSG='Hallo'             # ein Prompt, eine Antwort
make auto MSG='Prüfe die offenen Fragen in README.md' AUTO_TURNS=15
make doctor                       # Endpoint, Modell, Key, Budget
```

---

## Wie Werte ins Programm gelangen

Das Makefile setzt **keine** Kommandozeilen-Flags zusammen. Es exportiert seine
Variablen als `TURNS_*`-Umgebungsvariablen; die App liest sie beim Start.
Dadurch können Werte Leerzeichen, Anführungszeichen und Satzzeichen enthalten,
ohne dass die Shell sie zerlegt.

Beispiel: `make run CONTEXT_WINDOW=65536` wird zu
`TURNS_CONTEXT_WINDOW=65536 python3 -m turns chat`.

### Vorrangregeln

1. **Make-Variable auf der Kommandozeile** — `make run CONTEXT_WINDOW=65536`
2. **Make-Variable aus der Shell** — `CONTEXT_WINDOW=65536 make run`
   (funktioniert, weil das Makefile `?=` benutzt)
3. **Default im Makefile** — z. B. `CONTEXT_WINDOW ?= 32768`

Wichtig: `TURNS_*`-Variablen, die du in der Shell exportierst, werden vom
Makefile **überschrieben** (es exportiert seine eigenen Werte, notfalls leer).
Wer mit `make` arbeitet, benutzt die Make-Namen, nicht die `TURNS_*`-Namen.
Die `TURNS_*`-Namen sind für den direkten Aufruf gedacht:

```bash
python3 -m turns chat --context-window 65536
TURNS_CONTEXT_WINDOW=65536 python3 -m turns chat
```

Leere Make-Variablen sind kein Fehler: Die App behandelt eine leere
Umgebungsvariable wie „nicht gesetzt“ und nimmt ihren eigenen Default (z. B.
`RESERVE_OUTPUT` → `window/8`, geklemmt auf 512–4096).

Ausnahme: `DONE=''` ist eine bewusste Einstellung und schaltet die
Stop-Zeile ab; die App unterscheidet hier zwischen „leer“ und „nicht gesetzt“.

Ausnahme von der Überschreibregel: Provider-Keys wie `OPENROUTER_API_KEY`
werden von der App direkt gelesen und vom Makefile nicht angefasst. Sie
funktionieren also auch unter `make`.

---

## Targets

| Target | Was passiert | Netzwerk? |
| --- | --- | --- |
| `help` | Zeigt Targets, aktuelle Variablenwerte, Beispiel. Default. | nein |
| `run` | Alias für `chat`. | ja |
| `chat` | Interaktiver REPL-Chat. Jeder Turn wird in einer Session gespeichert. | ja |
| `local` | Wie `chat`, aber `PROVIDER=local` erzwungen. | ja |
| `openrouter` | Wie `chat`, aber `PROVIDER=openrouter` erzwungen; braucht einen Key. | ja |
| `once` | Ein Prompt, eine Antwort, dann Ende. Prompt aus `MSG`, sonst stdin. | ja |
| `auto` | Autonomer Lauf: mehrere Requests ohne menschliche Eingabe. | ja |
| `tools` | Listet die Function-Calls, die das Modell aufrufen darf. | nein |
| `context` | Zeigt Fenstergröße, Reserve, Watermarks und Autonomie-Defaults. | nein |
| `doctor` | Prüft Endpoint, listet Modelle, löst das Modell auf, zeigt Key-Status. | ja |
| `sessions` | Listet die letzten Sessions (`LIMIT`, Default 20). | nein |
| `show` | Druckt eine Session (`SESSION`, `LAST`). | nein |
| `test` | Unit-Tests des `turns`-Pakets, ohne Netzwerk. | nein |
| `check` | `compileall` + `test`. | nein |
| `clean` | Entfernt `turns/__pycache__` und `.pytest_cache`. Sessions bleiben. | nein |

`make doctor` beendet sich mit Exit-Code 2, wenn der Endpoint nicht erreichbar
ist oder kein Modell aufgelöst werden kann. Das ist Absicht: ein ehrlicher
Fehler statt eines stillen Fehlschlags.

---

## Variablen

### Endpoint

| Make | Umgebung | Default | Bedeutung |
| --- | --- | --- | --- |
| `PROVIDER` | `TURNS_PROVIDER` | `local` | `local`, `openrouter`, `openai` oder `custom`. Setzt Base-URL und Key-Variable. |
| `BASE_URL` | `TURNS_BASE_URL` | Provider-Preset | OpenAI-kompatible Basis, z. B. `http://127.0.0.1:8000/v1`. |
| `API_KEY` | `TURNS_API_KEY` | leer | Bearer-Token. Für `openrouter`/`openai` alternativ die Provider-Variable (`OPENROUTER_API_KEY`, `OPENAI_API_KEY`). |
| `MODEL` | `TURNS_MODEL` | leer | Modell-ID. Leer → lokales `/v1/models` wird gefragt und der erste Eintrag genommen. Bei Cloud-Providern ist ein explizites `MODEL` Pflicht; `MODEL=auto` erzwingt die erste Liste. |

### Kontextfenster

| Make | Umgebung | Default | Bedeutung |
| --- | --- | --- | --- |
| `CONTEXT_WINDOW` | `TURNS_CONTEXT_WINDOW` | `32768` | Gesamtfenster in Tokens. **Nie größer als das echte Modellfenster setzen.** |
| `RESERVE_OUTPUT` | `TURNS_RESERVE_OUTPUT` | `window/8`, 512–4096 | Platz, der für die Antwort freigehalten wird. `usable = window - reserve`. |
| `NOTIFY_AT` | `TURNS_NOTIFY_AT` | `0.60` | Ab diesem Anteil von `usable` bekommt das Modell den Hinweis „plane deine Schritte“. |
| `WARN_AT` | `TURNS_WARN_AT` | `0.80` | Ab hier: „schließe ab, vermeide große Tool-Ausgaben“. |
| `COMPACT_AT` | `TURNS_COMPACT_AT` | `0.90` | Ab hier werden ältere Turns vor dem Request zusammengefasst. |
| `KEEP_RECENT` | `TURNS_KEEP_RECENT` | `8` | So viele recente Nachrichten bleiben bei der Kompaktierung erhalten (plus letzte User-Anfrage). |
| `SUMMARY_TOKENS` | `TURNS_SUMMARY_TOKENS` | `768` | Zielgröße der Zusammenfassung. |

Die Watermarks sind Anteile von `usable`, nicht von `CONTEXT_WINDOW`. Bei
`CONTEXT_WINDOW=65536` und `RESERVE_OUTPUT=4096` sind also 61.440 Tokens
verfügbar; 90 % davon sind 55.296.

### Generierung

| Make | Umgebung | Default | Bedeutung |
| --- | --- | --- | --- |
| `TEMPERATURE` | `TURNS_TEMPERATURE` | `0.7` | Sampling-Temperatur. |
| `MAX_TOKENS` | `TURNS_MAX_TOKENS` | `RESERVE_OUTPUT` | Maximale Antwortlänge pro Request. Wird auf `usable` geklemmt. |
| `TIMEOUT` | `TURNS_TIMEOUT` | `300` | HTTP-Timeout in Sekunden. Lokale Modelle brauchen oft 15–90 s pro Antwort. |
| `RETRIES` | `TURNS_RETRIES` | `3` | Wiederholungen bei 429/5xx und Transportfehlern. 400/401 werden nie wiederholt. |
| `STREAM` | `TURNS_STREAM` | `1` | `1` = SSE-Streaming, `0` = komplette Antwort abwarten. |

### Tools

| Make | Umgebung | Default | Bedeutung |
| --- | --- | --- | --- |
| `TOOLS` | `TURNS_TOOLS` | `1` | `1` = Function-Calls anbieten, `0` = keine Tools im Request. |
| `TOOL_ROUNDS` | `TURNS_TOOL_ROUNDS` | `8` | Maximale Tool-Runden **innerhalb eines Requests**. |
| `TOOLS_FILE` | `TURNS_TOOLS_FILE` | leer | Python-Datei mit `register(registry)` oder `TOOLS = [...]` für eigene Tools. |

### Conversation und Sessions

| Make | Umgebung | Default | Bedeutung |
| --- | --- | --- | --- |
| `WORKSPACE` | `TURNS_WORKSPACE` | `.` | Sandbox für `read_file`, `list_dir`, `search`. Wird zu einem absoluten Pfad aufgelöst. |
| `SYSTEM` | `TURNS_SYSTEM` | eingebauter Prompt | Basis-Systemprompt. Für mehrzeilige Prompts ungeeignet — dafür `SYSTEM_FILE`. |
| `SYSTEM_FILE` | `TURNS_SYSTEM_FILE` | leer | Datei, deren Inhalt den Systemprompt ersetzt (z. B. `SELF.md`). Gewinnt gegen `SYSTEM`. |
| `SESSION_DIR` | `TURNS_SESSION_DIR` | `~/.local/state/turns` | Ablage der JSONL-Sessions und der Readline-History. |

### Autonomer Modus

| Make | Umgebung | Default | Bedeutung |
| --- | --- | --- | --- |
| `AUTO_TURNS` | `TURNS_AUTO_TURNS` | `10` | Maximale Anzahl kompletter Requests. Der Start-Prompt ist Turn 1. |
| `DONE` | `TURNS_DONE` | `DONE` | Stop-Zeile. Nur eine **eigene Zeile** zählt; Markdown-Reste und Satzzeichen werden toleriert. Leer = keine Stop-Zeile. |
| `CONTINUE` | `TURNS_CONTINUE` | verweist auf die Stop-Zeile | User-Nachricht zwischen zwei autonomen Turns. Der Default setzt `DONE` ein. |

`AUTO_TURNS` ist nicht `TOOL_ROUNDS`: Ein autonomer Turn ist ein vollständiger
Request inklusive aller Tool-Runden; `TOOL_ROUNDS` begrenzt nur die Tool-Runden
innerhalb eines Requests.

### Einmal-Prompt und Listen

| Make | Umgebung | Default | Bedeutung |
| --- | --- | --- | --- |
| `MSG` | `TURNS_PROMPT` | leer | Prompt für `once` und `auto`. Leer → stdin, falls gepipet. |
| `RESUME` | – | nicht gesetzt | Session-ID oder `latest`, um eine Session fortzusetzen (`chat`, `once`, `auto`). |
| `SESSION` | – | `latest` | Session für `show`. |
| `LAST` | – | `12` | Anzahl der Nachrichten, die `show` ausgibt. |
| `LIMIT` | – | `20` | Anzahl der Sessions, die `sessions` listet. |
| `PYTHON` | – | `python3` | Interpreter für `python3 -m turns`. |

---

## Beispiele

### Lokales Modell mit 64k-Fenster

```bash
make run CONTEXT_WINDOW=65536 RESERVE_OUTPUT=4096
```

Das Colibri-Modell hat 64k, wenn es läuft. `CONTEXT_WINDOW` nicht höher setzen, als
das Modell wirklich kann; die Runtime würde sonst erst zu spät kompaktieren.

### Ein Prompt mit Tool-Nutzung

```bash
make once MSG='Berechne 17*23 mit calc und antworte nur mit der Zahl.'
```

### OpenRouter

```bash
OPENROUTER_API_KEY=... make openrouter MODEL=anthropic/claude-sonnet-4.5 \
  CONTEXT_WINDOW=200000 RESERVE_OUTPUT=8192
```

`make openrouter` erzwingt `PROVIDER=openrouter`, auch wenn `PROVIDER` anders
gesetzt ist. Der Key kommt aus `OPENROUTER_API_KEY`, `API_KEY=...` oder (beim
direkten Aufruf) `TURNS_API_KEY=...`.

### Eigener OpenAI-kompatibler Endpoint

```bash
make run PROVIDER=custom BASE_URL=http://127.0.0.1:9000/v1 \
  MODEL=mein-modell API_KEY=...
```

### Autonom bis zur Stop-Zeile

```bash
make auto MSG='Lies README.md und liste die offenen Fragen in deiner Antwort.' \
  AUTO_TURNS=20 DONE=STOP \
  CONTINUE='Arbeite weiter. Antworte mit STOP auf einer eigenen Zeile, wenn du fertig bist.'
```

Wenn das Modell `STOP` in einer eigenen Zeile ausgibt, endet der Lauf sofort.
Sonst endet er nach 20 Requests mit `turn budget exhausted`. `DONE=''` schaltet
die Stop-Zeile ab; dann ist `AUTO_TURNS` die einzige Bremse.

### Session fortsetzen

```bash
make run RESUME=latest
make once MSG='Und jetzt die Gegenprobe.' RESUME=20261129-122926-b27e
make auto MSG='Nächstes Ziel' RESUME=latest AUTO_TURNS=5
```

Beim Fortsetzen wird die gespeicherte Summary und der Nachrichtenstand
rekonstruiert; der neue Prompt kommt als weitere User-Nachricht hinzu.

### Sessions ansehen

```bash
make sessions LIMIT=5
make show SESSION=latest LAST=20
make show SESSION=/pfad/zu/session.jsonl
```

### Systemprompt aus einer Datei

```bash
make run SYSTEM_FILE=SELF.md WORKSPACE=.
```

`SYSTEM_FILE` gewinnt gegen `SYSTEM`. Für kurze einzeilige Prompts reicht
`SYSTEM='...'`.

### Enge Watermarks

```bash
make run CONTEXT_WINDOW=32768 WARN_AT=0.70 COMPACT_AT=0.85 KEEP_RECENT=6
```

Muss `0.1 <= NOTIFY_AT < WARN_AT < COMPACT_AT < 1.0` erfüllen; sonst bricht die
App mit einer Konfigurationsmeldung ab.

---

## Prompts und Quoting

`MSG`, `CONTINUE` und `SYSTEM` werden als Umgebungsvariablen übergeben, nicht in
die Shell-Zeile eingesetzt. Damit funktionieren Leerzeichen und die meisten
Sonderzeichen.

```bash
make once MSG='Erkläre den Unterschied zwischen "reserve" und "usable".'
make once MSG="It's a single quote inside."
```

Zu beachten:

- **Einfache Anführungszeichen** in der Shell schützen Leerzeichen; ein
  Apostroph im Text verlangt doppelte Quotes oder eine andere Schreibweise.
- **`$` wird von Make expandiert.** Für ein literales Dollarzeichen `$$`
  schreiben: `make once MSG='Preis: $$5'`.
- **Mehrzeilige Prompts** gehören nicht in Make-Variablen. Nutze stdin:
  `make once < prompt.txt` oder `printf '%s' "$PROMPT" | make auto ...`.
- **`#`** kann in Make-Variablen als Kommentar missverstanden werden. Bei
  Prompts mit `#` ist stdin der sichere Weg.
- `MSG` ist leer und stdin ist kein Terminal → die App liest stdin. Ein
  versehentlich leerer Aufruf im Terminal endet mit einer klaren Meldung.

---

## Autonomer Modus im Detail

Ablauf von `make auto`:

1. Turn 1: `MSG` wird als User-Nachricht gesendet.
2. Turn 2..N: `CONTINUE` wird als neue User-Nachricht gesendet.
3. Nach jedem Turn prüft die Runtime, ob die Antwort eine Zeile enthält, die
   nach Entfernen von Markdown-Umhüllung (`*`, `` ` ``, Quotes) und
   Satzzeichen genau `DONE` entspricht.
4. Stop-Gründe: `stop line reached`, `turn budget exhausted`, `empty reply`,
   `interrupted` oder `error: ...`.

Jeder Turn durchläuft die normale Kontextverwaltung. Ein langer Lauf kann daher
mitten in der Autonomie kompaktieren; die Summary bleibt Teil der Session. In
der JSONL-Session stehen `auto_start`, `auto_turn` und `auto_end`.

Praktische Hinweise:

- Formuliere im Start-Prompt, woran „fertig“ erkennbar ist, und nimm dieselbe
  Zeile in `CONTINUE` auf.
- `AUTO_TURNS` ist die harte Obergrenze; verlass dich nicht allein auf das
  Modell.
- Ein Modell, das die Stop-Zeile nur in Prosa erwähnt („I am done“), löst
  **nicht** aus. Das ist Absicht.
- `DONE` ist case-insensitiv; `done`, `**DONE**` und `DONE.` zählen.

Die eingebauten Tools sind read-only: Ein autonomer Lauf kann lesen, suchen,
rechnen und berichten, aber keine Dateien ändern. Für schreibende Autonomie
musst du über `TOOLS_FILE` ein eigenes Tool ergänzen.

---

## Tests und Wartung

```bash
make test     # unittest discover, -v, ohne Netzwerk
make check    # compileall + test
make clean    # entfernt __pycache__ und .pytest_cache
```

`make clean` löscht **keine** Sessions. Die liegen standardmäßig unter
`~/.local/state/turns`; nur wenn du `SESSION_DIR` bewusst in das Repository
legst, musst du diesen Ordner selbst in `.gitignore` aufnehmen.

---

## Fehlerbehebung

| Symptom | Ursache / Lösung |
| --- | --- |
| `connection refused` | Kein Modellserver. `make doctor` prüft die URL; lokaler Default ist `http://127.0.0.1:8000/v1`. |
| `401` | Key fehlt oder falsch. `API_KEY=...` oder `OPENROUTER_API_KEY` setzen. |
| `no model set` | Cloud-Provider ohne `MODEL`. `make openrouter MODEL=...`. |
| `nothing to ask` | `MSG` leer und stdin ist ein Terminal. `MSG='...'` setzen oder stdin pipen. |
| `make` ignoriert exportierte `TURNS_*` | Das Makefile überschreibt sie. Benutze die Make-Namen (`CONTEXT_WINDOW`, `MODEL`, ...). |
| Modell läuft, aber `doctor` zeigt das falsche Modell | Lokal wird der erste `/v1/models`-Eintrag genommen. `MODEL=...` explizit setzen. |
| Autonomie endet nicht | Stop-Zeile wird nicht als eigene Zeile ausgegeben. `AUTO_TURNS` als harte Bremse setzen, `CONTINUE` präzisieren, ggf. `DONE` ändern. |
| Ständige Kompaktierung | Fenster zu klein für die Arbeit. `CONTEXT_WINDOW` erhöhen (nur bis zum echten Modelllimit), `RESERVE_OUTPUT` anpassen oder `KEEP_RECENT` senken. |
| Antwort dauert lange | Lokale Modelle brauchen 15–90 s. `TIMEOUT` hochsetzen; `STREAM=0` ändert nur die Anzeige, nicht die Rechenzeit. |
| `Fehler 2` nach einem Target | Die App hat einen Konfigurations-/Verbindungsfehler gemeldet; die Zeile darüber ist die eigentliche Ursache. |

---

## Was das Makefile bewusst nicht macht

- Es installiert nichts und verwaltet keine virtuellen Environments.
- Es baut keine Kommandozeilen-Flags aus Variablen; alles läuft über
  `TURNS_*`-Umgebungsvariablen.
- Es löscht keine Sessions und keine Nutzerdaten.
- Es kennt keine Modellfenster automatisch: `CONTEXT_WINDOW` muss zum Modell
  passen. Die App misst und kompaktiert, aber sie kann ein zu groß gesetztes
  Fenster nicht vor dem Server retten.

Weitere Details zur App, zu Watermarks, Kompaktierung und Function-Calls stehen
in `turns/README.md`.
