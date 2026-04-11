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
| Web-Scraping | trafilatura + BeautifulSoup4 | Text- und Bild-Extraktion von Websites |
| Notion-Integration | notion-client (Python SDK) | Einträge in Notion-Datenbank erstellen |
| Konfiguration | python-dotenv | Umgebungsvariablen aus `.env`-Datei |
| Bildersuche Fallback | DuckDuckGo Images (kein API-Key) | Cover-Foto wenn kein Thumbnail verfügbar |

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
ollama pull llama3.2

# Vision-Modell für Foto-Upload (nur bei Bedarf)
ollama pull llava          # ~4 GB, gute Qualität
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
| Ernährung | Select | `Fleisch`, `vegetarisch`, `Vegan` |
| Quellen | URL | – |
| Tags | Multi-Select | beliebig (vordefinierte Liste + Custom Tags möglich) |
| Dauer in min. | Zahl | – |
| Schwierigkeit | Select | `Easy`, `Mittel`, `Fuck` |

> **Wichtig:** Die Spaltennamen müssen exakt so geschrieben sein (inkl. Groß-/Kleinschreibung und Punkt).

**Vordefinierte Tags** (in der Vorschau als Checkboxen, beliebig erweiterbar via „Custom Tags"):

`LowCarb` · `High Protein` · `Low Fat` · `Dessert` · `Snacks` · `Backen` · `Salat` · `Grillen` · `Basics` · `Dips` · `Nudeln` · `Kartoffeln` · `Amerikanisch` · `Chinesisch` · `Deutsch` · `Französisch` · `Indisch` · `Italienisch` · `Orientalisch`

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

OLLAMA_MODEL=llama3.2
OLLAMA_VISION_MODEL=llava
OLLAMA_HOST=http://localhost:11434

WHISPER_MODEL_SIZE=base
WHISPER_LANGUAGE=de

FLASK_SECRET_KEY=ein-zufaelliger-string
```

| Variable | Beschreibung | Standard |
|---|---|---|
| `NOTION_API_KEY` | Notion Integration Token (`ntn_...`) | – |
| `NOTION_DATABASE_ID` | ID der Ziel-Datenbank | – |
| `OLLAMA_MODEL` | LLM für Textverarbeitung | `llama3.2` |
| `OLLAMA_VISION_MODEL` | Vision-Modell für Foto-Upload | `llava` |
| `OLLAMA_HOST` | Ollama API URL | `http://localhost:11434` |
| `WHISPER_MODEL_SIZE` | Whisper-Modellgröße (`tiny` / `base` / `small` / `medium`) | `base` |
| `WHISPER_LANGUAGE` | Sprache für Whisper-Transkription | `de` |
| `FLASK_SECRET_KEY` | Geheimer Schlüssel für Flask | `change-me` |

> Beim ersten Start lädt faster-whisper das Modell automatisch herunter (~150 MB für `base`).

---

## Starten

### Per Doppelklick (empfohlen)

```
start.bat  →  startet Flask + öffnet http://localhost:5000 automatisch im Browser
```

Die Batch-Datei aktiviert das virtuelle Environment (falls vorhanden), startet den Server im Hintergrund und öffnet den Browser nach 2 Sekunden.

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
  Website    →  Text via trafilatura, Bild via og:image
     ↓
Ollama verarbeitet Text  →  strukturiertes Rezept-JSON
     ↓
Ernährungsart wird anhand der Zutaten automatisch verifiziert
     ↓
Vorschau (alle Felder editierbar, Custom Tags möglich)
     ↓
Notion-Eintrag erstellen:
  - Cover-Bild (Thumbnail oder DuckDuckGo-Fallback)
  - Properties: Name, Ernährung, Quelle, Tags, Dauer, Schwierigkeit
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

## Projektstruktur

```
Rezeptotron/
├── app.py                  # Flask-App, Routen, Store-Management
├── start.bat               # Startet App + öffnet Browser (Windows)
├── notDB.env               # Konfiguration (nicht ins Git!)
├── notDB.env.example       # Vorlage mit allen Variablen (ohne Werte)
├── requirements.txt        # Python-Abhängigkeiten
├── README.md               # Diese Datei
├── modules/
│   ├── extractor.py        # URL-Erkennung, Content-Extraktion, Whisper, Vision, Bildersuche
│   ├── ai_processor.py     # Ollama-Prompt, JSON-Parsing, Ernährungs-Verifikation
│   └── notion_writer.py    # Notion API Integration (Properties + Toggle-Blocks)
├── templates/
│   ├── index.html          # Startseite (URL / Foto / Massenverarbeitung)
│   ├── preview.html        # Editierbare Vorschau mit Custom Tags
│   └── success.html        # Erfolgsseite mit Notion-Link
└── static/
    ├── style.css           # Warmes Dark-Theme
    └── app.js              # SSE-Fortschritt, Bulk-Queue, Foto-Upload, Formular-Handling
```

---

## Notion-Seitenstruktur

Jede gespeicherte Seite enthält:

- **Cover-Bild** – Thumbnail aus der Quelle oder DuckDuckGo-Fallback
- **Properties** – Name, Ernährung, Quelle, Tags, Dauer, Schwierigkeit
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
