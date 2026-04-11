import json
import os
import tempfile
import time
import uuid

from dotenv import load_dotenv
from flask import Flask, render_template, request, redirect, url_for, Response, stream_with_context

load_dotenv(dotenv_path=os.path.join(os.path.dirname(__file__), "notDB.env"))

app = Flask(__name__)
app.secret_key = os.getenv("FLASK_SECRET_KEY", "change-me")

VALID_TAGS = [
    "LowCarb", "Amerikanisch", "Chinesisch", "Italienisch", "Deutsch",
    "Kartoffeln", "Nudeln", "High Protein", "Dessert", "Snacks",
    "Low Fat", "Indisch", "Grillen", "Orientalisch", "Basics",
    "Dips", "Salat", "Backen", "Französisch",
]

ALLOWED_IMAGE_EXTENSIONS = {"jpg", "jpeg", "png", "webp", "heic"}
MAX_UPLOAD_BYTES = 20 * 1024 * 1024  # 20 MB
STORE_TTL_SECONDS = 1800             # Einträge nach 30 Min. verwerfen

# {token: {"data": {...}, "ts": float}}
_recipe_store: dict[str, dict] = {}


def _store_put(token: str, data: dict) -> None:
    _recipe_store[token] = {"data": data, "ts": time.time()}
    # Veraltete Einträge bereinigen
    cutoff = time.time() - STORE_TTL_SECONDS
    expired = [k for k, v in _recipe_store.items() if v["ts"] < cutoff]
    for k in expired:
        _recipe_store.pop(k, None)


def _store_pop(token: str) -> dict | None:
    entry = _recipe_store.pop(token, None)
    if entry is None:
        return None
    if time.time() - entry["ts"] > STORE_TTL_SECONDS:
        return None
    return entry["data"]


def _allowed_image(filename: str) -> bool:
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_IMAGE_EXTENSIONS


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/extract-stream")
def extract_stream():
    url = request.args.get("url", "").strip()
    yolo = request.args.get("yolo", "0") == "1"

    def generate():
        if not url:
            yield "data: ERROR:Bitte eine URL eingeben.\n\n"
            return

        try:
            from modules.extractor import detect_url_type, extract_content, search_fallback_image
            from modules.ai_processor import extract_recipe

            url_type = detect_url_type(url)
            type_labels = {
                "youtube": "YouTube-Video",
                "tiktok": "TikTok-Video",
                "instagram": "Instagram-Post",
                "website": "Website",
            }
            label = type_labels.get(url_type, "Inhalt")
            yield f"data: STATUS:{label} wird analysiert…\n\n"

            if url_type in ("tiktok", "instagram", "youtube"):
                yield "data: STATUS:Video-Inhalt wird extrahiert – bei fehlenden Untertiteln läuft Whisper-Transkription (kann 2–5 Min. dauern)…\n\n"
            else:
                yield "data: STATUS:Seite wird geladen und Text wird extrahiert…\n\n"

            content = extract_content(url)

            # DEBUG
            text_preview = content.get("text", "")
            print(f"[DEBUG] Extrahierter Text ({len(text_preview)} Zeichen):")
            print(text_preview[:1000] or "(LEER)")
            print(f"[DEBUG] Thumbnail: {content.get('thumbnail_url', '(keins)')}")

            if len(text_preview.strip()) < 150:
                if url_type in ("tiktok", "instagram"):
                    msg = (
                        "Kein verwertbarer Text gefunden. Mögliche Ursachen: "
                        "Der Post ist privat oder auf deinen Account beschränkt, "
                        "das Video hat keine Untertitel, oder die Transkription hat nichts erkannt."
                    )
                elif url_type == "youtube":
                    msg = (
                        "Kein verwertbarer Text gefunden. Das Video hat möglicherweise keine Untertitel – "
                        "in dem Fall läuft Whisper-Transkription, die aber keinen Ton erkannt hat. "
                        "Prüfe ob das Video Sprache enthält und nicht gesperrt ist."
                    )
                else:
                    msg = (
                        "Aus dieser URL konnte kein Rezept-Text extrahiert werden. "
                        "Bitte prüfe ob der Link ein Rezept enthält oder ob die Seite öffentlich zugänglich ist."
                    )
                yield f"data: ERROR:{msg}\n\n"
                return

            yield "data: STATUS:KI verarbeitet den Rezept-Text mit Ollama…\n\n"
            recipe = extract_recipe(content, url)

            # DEBUG
            print(f"[DEBUG] Recipe von Ollama: {json.dumps(recipe, ensure_ascii=False, indent=2)}")

            thumbnail_url = content.get("thumbnail_url", "")
            if not thumbnail_url:
                yield "data: STATUS:Kein Bild gefunden – suche passendes Foto…\n\n"
                thumbnail_url = search_fallback_image(recipe.get("titel", url))

            token = str(uuid.uuid4())
            _store_put(token, {
                "recipe": recipe,
                "thumbnail_url": thumbnail_url,
                "source_url": url,
            })
            if yolo:
                yield f"data: YOLO:{token}\n\n"
            else:
                yield f"data: DONE:{token}\n\n"

        except Exception as e:
            yield f"data: ERROR:{e}\n\n"

    return Response(
        stream_with_context(generate()),
        content_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.route("/upload-image", methods=["POST"])
def upload_image():
    file = request.files.get("image")
    if not file or not file.filename or not _allowed_image(file.filename):
        return {"error": "Ungültige Datei. Erlaubt: jpg, png, webp, heic"}, 400

    file.seek(0, 2)
    size = file.tell()
    file.seek(0)
    if size > MAX_UPLOAD_BYTES:
        return {"error": f"Datei zu groß (max. {MAX_UPLOAD_BYTES // 1024 // 1024} MB)"}, 400

    try:
        from modules.extractor import extract_from_image, search_fallback_image
        from modules.ai_processor import extract_recipe

        suffix = "." + file.filename.rsplit(".", 1)[1].lower()
        tmp_path = None
        with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp:
            file.save(tmp)
            tmp_path = tmp.name

        try:
            content = extract_from_image(tmp_path)
        finally:
            if tmp_path and os.path.exists(tmp_path):
                os.unlink(tmp_path)

        recipe = extract_recipe(content, "")
        thumbnail_url = search_fallback_image(recipe.get("titel", "Rezept"))

        token = str(uuid.uuid4())
        _store_put(token, {
            "recipe": recipe,
            "thumbnail_url": thumbnail_url,
            "source_url": "",
        })
        return {"token": token}

    except Exception as e:
        return {"error": str(e)}, 500


@app.route("/preview")
def preview():
    token = request.args.get("token", "")
    data = _store_pop(token)
    if not data:
        return redirect(url_for("index"))
    return render_template("preview.html", valid_tags=VALID_TAGS, **data)


@app.route("/save-yolo", methods=["POST"])
def save_yolo():
    """YOLO-Modus: Rezept direkt aus dem Store speichern ohne Vorschau."""
    token = request.form.get("token", "")
    data = _store_pop(token)
    is_json = request.headers.get("Accept") == "application/json"
    if not data:
        if is_json:
            return {"error": "Token abgelaufen oder ungültig."}, 400
        return render_template("index.html", error="YOLO-Token abgelaufen oder ungültig. Bitte nochmal extrahieren.")

    try:
        from modules.notion_writer import create_recipe_page
        notion_url = create_recipe_page(
            data["recipe"],
            data["thumbnail_url"],
            data["source_url"],
        )
    except Exception as e:
        if is_json:
            return {"error": f"Fehler beim Speichern in Notion: {e}"}, 500
        return render_template("index.html", error=f"Fehler beim Speichern in Notion: {e}")

    if is_json:
        return {"notion_url": notion_url, "titel": data["recipe"].get("titel", "Rezept")}
    return render_template("success.html", notion_url=notion_url, titel=data["recipe"].get("titel", "Rezept"))


@app.route("/save", methods=["POST"])
def save():
    is_json = request.headers.get("Accept") == "application/json"
    try:
        selected_tags = request.form.getlist("tags")
        custom_tags = [t.strip() for t in request.form.get("custom_tags", "").split(",") if t.strip()]
        all_tags = list(dict.fromkeys(selected_tags + custom_tags))

        dauer_raw = request.form.get("dauer", "").strip()
        dauer = int(dauer_raw) if dauer_raw.isdigit() else 0

        recipe = {
            "titel": request.form.get("titel", ""),
            "ernaehrung": request.form.get("ernaehrung", "Fleisch"),
            "tags": all_tags,
            "dauer": dauer,
            "schwierigkeit": request.form.get("schwierigkeit", "Mittel"),
            "zutaten": _split_lines(request.form.get("zutaten", "")),
            "zubereitung_kurz": _split_lines(request.form.get("zubereitung_kurz", "")),
            "zubereitung_ausfuehrlich": _split_paragraphs(request.form.get("zubereitung_ausfuehrlich", "")),
        }
        thumbnail_url = request.form.get("thumbnail_url", "")
        source_url = request.form.get("source_url", "")

        from modules.notion_writer import create_recipe_page
        notion_url = create_recipe_page(recipe, thumbnail_url, source_url)
    except Exception as e:
        if is_json:
            return {"error": f"Fehler beim Speichern in Notion: {e}"}, 500
        return render_template("index.html", error=f"Fehler beim Speichern in Notion: {e}")

    if is_json:
        return {"notion_url": notion_url, "titel": recipe["titel"]}
    return render_template("success.html", notion_url=notion_url, titel=recipe["titel"])


def _split_lines(text: str) -> list[str]:
    return [line.strip() for line in text.splitlines() if line.strip()]


def _split_paragraphs(text: str) -> list[str]:
    """Split on blank lines so each visual paragraph becomes one Notion block."""
    import re
    return [p.strip() for p in re.split(r'\n\s*\n', text) if p.strip()]


@app.route("/shutdown", methods=["POST"])
def shutdown():
    os._exit(0)


if __name__ == "__main__":
    app.run(debug=True, port=5000)
