# Rezeptotron

Lokale Flask-Webapp die Rezepte aus YouTube-Videos, TikTok, Instagram, Websites und Fotos extrahiert und als strukturierten Eintrag in eine Notion-Datenbank schreibt.

---

## Tech Stack

| Komponente | Technologie | Zweck |
|---|---|---|
| Backend | Python 3.11+ / Flask 3.x | Web-Server, Routing, SSE-Streaming |
| KI-Textverarbeitung | Ollama (lokal) | Rezept-Extraktion aus Text via LLM |
| KI-Bildverarbeitung | Ollama Vision (lokal) | Text aus Foto-Uploads ablesen (OCR) |
| Video-Transkription | faster-whisper (lokal) | Audio → Text wenn keine Untertitel vorhanden |
| Video-Metadaten | yt-dlp | Titel, Beschreibung, Thumbnail, Untertitel |
| YouTube-Untertitel | youtube-transcript-api | Direkte Transkript-Abfrage via YouTube API |
| Rezeptdaten (Web) | schema.org/Recipe JSON-LD | Exakte Zutaten, Schritte, Dauer, Titel, Bild direkt aus der Seite |
| Web-Scraping | trafilatura + BeautifulSoup4 | Text-Fallback wenn keine strukturierten Daten vorhanden |
| Notion-Integration | notion-client (Python SDK) | Einträge in Notion-Datenbank erstellen |
| Konfiguration | python-dotenv | Umgebungsvariablen aus `.env`-Datei |
| Bildersuche Fallback | Openverse → Wikimedia Commons → DuckDuckGo | Cover-Foto wenn die Seite keins liefert (keine API-Keys nötig) |
| Cover-Hosting | Notion File Upload API | Bild wird in Notion hochgeladen statt verlinkt |

---

## Voraussetzungen

### System

- **Python 3.11 oder neuer**
- **ffmpeg** im System-PATH (für Audio-Extraktion via yt-dlp)
  - Windows via winget: `winget install ffmpeg`
  - oder manuell: [ffmpeg.org/download.html](https://ffmpeg.org/download.html)
- **Ollama** lokal installiert und gestartet
  - Download: [ollama.com](https://ollama.com)
  - Nach Installation startet Ollama automatisch als Hintergrunddienst

### Ollama-Modelle

```bash
# Text-Modell für Rezept-Extraktion (erforderlich)
ollama pull qwen2.5:7b      # ~4,7 GB, stabiles JSON
# Alternativ bei viel RAM: ollama pull qwen2.5:14b

# Vision-Modell für Foto-Upload (nur bei Bedarf)
ollama pull qwen2.5vl:7b   # ~6 GB, liest Text auf Fotos deutlich besser als llava
# Alternativ kleiner/schneller:
ollama pull moondream      # ~1.7 GB
```

### Notion

1. Unter [notion.so/profile/integrations](https://www.notion.so/profile/integrations) eine neue **interne Integration** anlegen (Name z.B. „Rezeptotron")
2. Den API-Token kopieren (`ntn_...`)
3. Die Ziel-Datenbank in Notion öffnen → **`•••`** → **Verbindungen** → Integration hinzufügen
4. Die Datenbank-ID aus der URL kopieren (32-stellige Zeichenkette)

**Erforderliche Spalten in der Notion-Datenbank:**

| Spaltenname | Typ | Erlaubte Werte |
|---|---|---|
| Rezept | Titel | – |
| Ernährung | Select | `Fleisch`, `Fisch`, `Vegetarisch`, `Vegan` – bleibt leer, wenn die Zutatenliste keine Entscheidung erlaubt |
| Küche | Select | `Deutsch`, `Italienisch`, `Französisch`, `Amerikanisch`, `Türkisch`, `Griechisch`, `Orientalisch`, `Indisch`, `Ostasiatisch`, `Iberisch`, `Lateinamerikanisch`, `Afrikanisch`, `Sonstige` |
| Gerichtstyp | Select | `Hauptgericht`, `Beilage`, `Snack`, `Dessert`, `Backware`, `Soße/Dip`, `Salat`, `Suppe`, `Frühstück`, `Grundrezept` |
| Ernährungsziel | Multi-Select | `High Protein`, `Low Carb`, `Low Fat` – darf leer bleiben |
| Hauptzutat | Multi-Select | `Kartoffeln`, `Nudeln`, `Reis`, `Hülsenfrüchte`, `Tofu/Soja`, `Pilze`, `Kürbis`, `Gemüse`, `Käse`, `Brot/Teig` (1–3) |
| Zubereitungsart | Multi-Select | `Ofen`, `Pfanne`, `Topf`, `Airfryer`, `Grill`, `Kalt` (1–3) |
| Quellen | URL | nur echte Links |
| Quellenhinweis | Text | Freitext statt Link („Bild im Anhang", „Eigene Idee") |
| Dauer gesamt (min) | Zahl | inkl. Ruhe-, Geh- und Gefrierzeiten |
| Schwierigkeit | Select | `Easy`, `Mittel`, `Fuck` |
| Schon mal getestet? | Status | Import setzt immer `Nicht probiert` |
| Bereinigung | Select | `Löschen`, `Merge nötig`, `Geprüft OK` – der Import setzt nur `Merge nötig` |

> **Wichtig:** Die Spaltennamen müssen exakt so geschrieben sein (inkl. Groß-/Kleinschreibung und Klammern).

**Was der Import bewusst nicht schreibt:** `Tags` (durch die fünf Properties oben ersetzt),
`Bewertung` und `Gekocht am` – eine Bewertung ohne „Probiert" wäre ein Widerspruch.

---

## Installation

```bash
# 1. Projektordner öffnen
cd Rezeptotron

# 2. Virtuelle Umgebung anlegen (empfohlen)
python -m venv .venv
.venv\Scripts\activate         # Windows
# source .venv/bin/activate    # macOS/Linux

# 3. Abhängigkeiten installieren
pip install -r requirements.txt

# 4. Konfigurationsdatei befüllen
# notDB.env existiert bereits – Werte eintragen (siehe unten)
```

---

## Konfiguration (`notDB.env`)

```env
NOTION_API_KEY=ntn_xxxxxxxxxxxxxxxxxxxx
NOTION_DATABASE_ID=xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx

OLLAMA_MODEL=qwen2.5:7b
OLLAMA_NUM_CTX=8192
MAX_INPUT_CHARS=12000
OLLAMA_VISION_MODEL=qwen2.5vl:7b
OLLAMA_HOST=http://localhost:11434

WHISPER_MODEL_SIZE=small
WHISPER_LANGUAGE=

FLASK_SECRET_KEY=ein-zufaelliger-string
```

| Variable | Beschreibung | Standard |
|---|---|---|
| `NOTION_API_KEY` | Notion Integration Token (`ntn_...`) | – |
| `NOTION_DATABASE_ID` | ID der Ziel-Datenbank | – |
| `OLLAMA_MODEL` | LLM für Textverarbeitung | `qwen2.5:7b` |
| `OLLAMA_NUM_CTX` | Kontextfenster. Zu klein = Ollama schneidet den Prompt still ab | `8192` |
| `MAX_INPUT_CHARS` | Maximale Zeichen Rezepttext an das Modell | `12000` |
| `OLLAMA_VISION_MODEL` | Vision-Modell für Foto-Upload | `qwen2.5vl:7b` |
| `OLLAMA_HOST` | Ollama API URL | `http://localhost:11434` |
| `WHISPER_MODEL_SIZE` | Whisper-Modellgröße (`tiny` / `base` / `small` / `medium`) | `small` |
| `WHISPER_LANGUAGE` | Sprache für Whisper. **Leer lassen = automatisch erkennen.** Ein festes `de` macht englische Videos zu Kauderwelsch | _(leer)_ |
| `FLASK_SECRET_KEY` | Geheimer Schlüssel für Flask | `change-me` |

> Beim ersten Start lädt faster-whisper das Modell automatisch herunter (~150 MB für `base`).

---

## Starten

### Per Doppelklick (empfohlen)

```
start.bat  →  startet Flask + öffnet http://localhost:5000 automatisch im Browser
```

Die Batch-Datei prüft, ob auf Port 5000 schon eine alte Instanz läuft (und bietet an, sie zu
beenden), startet Ollama falls nötig, nutzt das venv falls vorhanden und wartet, bis die App
tatsächlich antwortet, bevor sie den Browser öffnet.

### Manuell

```bash
python app.py
# → http://localhost:5000
```

Ollama muss laufen (startet nach Installation automatisch als Dienst).

### Beenden

In der Webapp oben rechts auf den **⏻ Power-Button** klicken → Bestätigen → Programm beendet sich.

---

## Funktionsweise

### URL-Modus

```
URL eingeben
     ↓
URL-Typ erkennen  →  YouTube / TikTok / Instagram / Website
     ↓
Inhalt extrahieren:
  YouTube    →  Transkript via youtube-transcript-api  →  Fallback: Whisper
  TikTok/IG  →  Untertitel via yt-dlp                 →  Fallback: Audio + Whisper
  Website    →  1. schema.org/Recipe JSON-LD (exakte Daten, keine KI nötig)
                2. Fallback: Text via trafilatura + Bild via og:image
     ↓
Vorab: Quell-URL gegen die vorhandenen Einträge prüfen
  Schon importiert?  →  Abbruch, bevor Whisper 5 Minuten transkribiert
     ↓
Bei strukturierten Daten:
  Zutaten, Schritte, Dauer, Titel werden 1:1 übernommen
  Ollama macht nur noch Einordnung (Küche, Gerichtstyp, …) + Kurzfassung
Sonst:
  Ollama extrahiert alles aus dem Text  →  JSON-Schema-gebundene Antwort
     ↓
Nachkontrolle ohne KI (modules/diet.py, sanity.py, taxonomy.py):
  - Zutaten, die nur im Zubereitungstext stehen, werden ergänzt und markiert
  - Ernährung wird allein aus der Zutatenliste bestimmt, nie aus dem Namen;
    ist sie nicht eindeutig, bleibt das Feld leer
  - Dauer: unplausible Werte werden aus den Zeitangaben im Text neu gerechnet
  - "Low Carb" fliegt raus, wenn Kartoffeln, Nudeln, Reis oder Mehl drin sind
  - Zubereitungsart kommt aus den Schritten (Ofen UND Pfanne = beide)
  - Titel wird bereinigt (Seitenname, "Rezept"-Suffix, Emoji)
     ↓
Titelbild: Kandidaten werden der Reihe nach geladen, erstes echtes Bild gewinnt
     ↓
Vorschau (alle Felder editierbar, Korrekturen werden oben als Hinweis gezeigt)
     ↓
Notion-Eintrag erstellen:
  - Gleiche Quell-URL   →  Import wird abgelehnt
  - Ähnlicher Name      →  Import läuft, Bereinigung = "Merge nötig"
  - Cover-Bild wird zu Notion hochgeladen (läuft nicht ab), Notfall: externer Link
  - Toggle-H1-Blocks: Zutaten / Zubereitung kurz / Zubereitung ausführlich
  - Embed-Block mit Original-URL
```

### Foto-Modus

```
Bild hochladen (Drag & Drop oder Klick, max. 20 MB)
     ↓
Ollama Vision liest den sichtbaren Text ab (OCR)
     ↓
Gleiche Ollama-Pipeline wie URL-Modus
     ↓
Vorschau → Speichern in Notion
```

### Massenverarbeitungs-Modus

```
Mehrere URLs einfügen (eine pro Zeile)
     ↓
Rezepte werden sequenziell verarbeitet
     ↓
Normal:  Nach jeder Extraktion → Vorschau → Speichern & Weiter → nächstes Rezept
YOLO:    Alle Rezepte werden ohne Vorschau direkt in Notion gespeichert
     ↓
Live-Fortschrittsanzeige: ⏸ Wartend → ⏳ Verarbeitung → ✅ Gespeichert / ❌ Fehler
Fehlerhafte URLs werden übersprungen, die Queue läuft weiter
```

### YOLO-Modus

Die Checkbox **„⚡ YOLO-Modus"** ist in allen drei Modi verfügbar (URL, Foto, Massenverarbeitung). Wenn aktiv, wird die Vorschau übersprungen und das Rezept sofort in Notion gespeichert – ohne Bearbeitungsmöglichkeit.

---

## Cookies für Instagram und TikTok

Posts, die einen angemeldeten Account brauchen, gehen nur mit Cookies. Export:

```
cookies_export.bat
```

Das Skript liest die Cookies per yt-dlp aus dem gewählten Browser und schreibt
`%USERPROFILE%\cookies.txt`. Danach in `notDB.env` eintragen:

```env
YTDLP_COOKIES_FILE=C:\Users\<DeinName>\cookies.txt
```

**Der Browser muss dabei vollständig geschlossen sein** — Chromium-Browser sperren ihre
Cookie-Datenbank, solange sie laufen (auch im Tray).

**Chrome/Edge ab Version 127** verschlüsseln Cookies zusätzlich mit App-Bound Encryption,
an die yt-dlp nicht herankommt. Dann entweder **Firefox** verwenden oder die Datei mit der
Erweiterung *Get cookies.txt LOCALLY* exportieren und nach `%USERPROFILE%\cookies.txt` legen.

Die Datei enthält deine angemeldete Sitzung — nicht weitergeben. `cookies.txt` steht in `.gitignore`.

Die App prüft die Datei bei jedem Abruf und meldet im Terminal **und** in der Fehlermeldung,
wenn sie fehlt, keine passenden Domains enthält oder abgelaufen ist — statt wie früher nur
„Kein verwertbarer Text gefunden". Gelesen werden dabei ausschließlich Domain und
Ablaufdatum, niemals Cookie-Werte.

---

## Titelbild in der Vorschau

Das Titelbild ist in der Vorschau frei wählbar:

- **Vorschläge anklicken** – alle Bildkandidaten der Seite, die sich tatsächlich laden ließen
- **Eigene Bild-URL** einfügen (wird vor der Übernahme geprüft)
- **Andere Bilder suchen** – sucht Fotos zum Rezeptnamen über Openverse und Wikimedia Commons
- **Eigenes Foto** vom Rechner hochladen
- **Ohne Bild** speichern

Das gewählte Bild wird beim Speichern **zu Notion hochgeladen**, nicht verlinkt. Damit bleiben
Cover dauerhaft sichtbar – externe Links von Instagram- und TikTok-CDNs laufen nach Stunden
bis Tagen ab und hinterlassen sonst einen leeren Header.

---

## Tests

```bash
venv\Scripts\python -m pip install -r requirements-dev.txt
venv\Scripts\python -m pytest -q
```

Die Tests decken die Stellen ab, die zuvor still falsches Verhalten hatten: Ernährungs-Erkennung, Dublettenprüfung, Dauer-Plausibilität,
Titel-Bereinigung, Tag-Mapping, JSON-LD-Parsing, Bildprüfung und die Notion-Select-Schreibweise.
Sie brauchen weder Netz noch Ollama noch Notion.

---

## Projektstruktur

```
Rezeptotron/
├── app.py                  # Flask-App, Routen, Store-Management
├── start.bat               # Startet App + Ollama, öffnet Browser (Windows)
├── cookies_export.bat      # Cookies für Instagram/TikTok exportieren
├── notDB.env               # Konfiguration (nicht ins Git!)
├── notDB.env.example       # Vorlage mit allen Variablen (ohne Werte)
├── requirements.txt        # Python-Abhängigkeiten
├── README.md               # Diese Datei
├── modules/
│   ├── extractor.py        # URL-Erkennung, Content-Extraktion, Whisper, Vision
│   ├── recipe_schema.py    # schema.org/Recipe aus JSON-LD und Microdata lesen
│   ├── recipe_tags.py      # Kanonische Tag-Liste + Synonym-Mapping (eine Quelle)
│   ├── images.py           # Bild prüfen, laden, YouTube-Fallbackkette, Bildersuche
│   ├── cookies.py          # Prüft die yt-dlp-Cookie-Datei (nur Domains, nie Werte)
│   ├── ai_processor.py     # Ollama (JSON-Schema, num_ctx) + Nachkontrolle
│   ├── diet.py             # Ernährung aus der Zutatenliste, Zeile für Zeile
│   ├── taxonomy.py         # Küche/Gerichtstyp/Ziel/Hauptzutat/Zubereitungsart
│   ├── sanity.py           # Dauer-Plausibilität, fehlende Zutaten
│   ├── duplicates.py       # Quell-URL- und Namensabgleich gegen Notion
│   └── notion_writer.py    # Notion API (Properties, Toggle-Blocks, Cover-Upload)
├── tests/
│   └── test_rezeptotron.py # Regressionstests (ohne Netz, Ollama oder Notion)
├── templates/
│   ├── index.html          # Startseite (URL / Foto / Massenverarbeitung)
│   ├── preview.html        # Editierbare Vorschau mit Prüf-Hinweisen
│   └── success.html        # Erfolgsseite mit Notion-Link
└── static/
    ├── style.css           # Warmes Dark-Theme
    └── app.js              # SSE-Fortschritt, Bulk-Queue, Foto-Upload, Formular-Handling
```

---

## Notion-Seitenstruktur

Jede gespeicherte Seite enthält:

- **Cover-Bild** – Thumbnail aus der Quelle oder DuckDuckGo-Fallback
- **Properties** – Name, Ernährung, Küche, Gerichtstyp, Ernährungsziel, Hauptzutat, Zubereitungsart, Quelle, Dauer, Schwierigkeit
- **▶ Zutaten** – Toggle Heading 1, Bullet-Liste mit gelbem Hintergrund
- **▶ Zubereitung (kurz)** – Toggle Heading 1, Bullet-Liste mit gelbem Hintergrund
- **▶ Zubereitung (ausführlich)** – Toggle Heading 1, Paragraphen mit gelbem Hintergrund
- **Embed** – Original-URL eingebettet

---

## Bekannte Einschränkungen

- **TikTok/Instagram Embeds** in Notion werden nicht als Videos gerendert – der Link wird trotzdem gespeichert
- **Whisper-Transkription** dauert bei langen Videos 2–5 Minuten (CPU-basiert)
- **Foto-Upload** erfordert ein Ollama Vision-Modell. Fehlermeldung mit `ollama pull`-Befehl wenn nicht vorhanden
- **Notion Cover-Bild** bei Foto-Uploads: da kein öffentlicher Bild-URL verfügbar ist, wird ein passendes Foto via DuckDuckGo gesucht
- Die App ist für den **lokalen Einzelbetrieb** ausgelegt – kein Auth, kein Multi-User
- Vorschau-Daten (zwischen Extraktion und Speichern) werden nach **30 Minuten** automatisch verworfen
- **Massenverarbeitung** läuft sequenziell – parallele Verarbeitung ist nicht vorgesehen (Ollama läuft lokal)
