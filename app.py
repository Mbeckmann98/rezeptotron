import json
import os
import secrets
import tempfile
import time
import uuid

from dotenv import load_dotenv
from flask import Flask, render_template, request, redirect, url_for, Response, stream_with_context

load_dotenv(dotenv_path=os.path.join(os.path.dirname(__file__), "notDB.env"))

app = Flask(__name__)
app.secret_key = os.getenv("FLASK_SECRET_KEY", "change-me")

from modules import taxonomy  # Auswahllisten der Notion-Properties, eine Quelle
from modules.diet import DIET_VALUES

# Without this, any web page you happen to open could POST to
# localhost:5000/shutdown and kill the app. Regenerated on every start.
SHUTDOWN_TOKEN = secrets.token_urlsafe(16)

ALLOWED_IMAGE_EXTENSIONS = {"jpg", "jpeg", "png", "webp", "heic"}
MAX_UPLOAD_BYTES = 20 * 1024 * 1024  # 20 MB
# Bulk runs extract everything first and only then wait for approval, so a
# long batch of videos must not expire before the user gets to review it.
STORE_TTL_SECONDS = 4 * 3600         # Einträge nach 4 Std. verwerfen

# {token: {"data": {...}, "ts": float}}
_recipe_store: dict[str, dict] = {}


def _store_put(token: str, data: dict) -> None:
    _recipe_store[token] = {"data": data, "ts": time.time()}
    # Veraltete Einträge bereinigen
    cutoff = time.time() - STORE_TTL_SECONDS
    expired = [k for k, v in _recipe_store.items() if v["ts"] < cutoff]
    for k in expired:
        _recipe_store.pop(k, None)


def _store_get(token: str) -> dict | None:
    """Read without consuming, so reloading the preview page keeps working."""
    entry = _recipe_store.get(token)
    if entry is None or time.time() - entry["ts"] > STORE_TTL_SECONDS:
        return None
    return entry["data"]


def _store_pop(token: str) -> dict | None:
    data = _store_get(token)
    _recipe_store.pop(token, None)
    return data


def _allowed_image(filename: str) -> bool:
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_IMAGE_EXTENSIONS


# Cover images the user picked or uploaded in the preview. Keyed the same way
# as the recipe store; the form only carries the short "cover:<token>" ref.
# {token: {"data": {...image...}, "ts": float}}
_cover_store: dict[str, dict] = {}
COVER_REF_PREFIX = "cover:"


def _cover_put(image: dict) -> str:
    token = str(uuid.uuid4())
    _cover_store[token] = {"data": image, "ts": time.time()}
    cutoff = time.time() - STORE_TTL_SECONDS
    for k in [k for k, v in _cover_store.items() if v["ts"] < cutoff]:
        _cover_store.pop(k, None)
    return COVER_REF_PREFIX + token


def _resolve_cover(ref: str):
    """Turn a form value into something the Notion writer understands.

    Plain URLs are passed through and fetched at save time; "cover:<token>"
    resolves to image bytes already held in memory.
    """
    ref = (ref or "").strip()
    if not ref.startswith(COVER_REF_PREFIX):
        return ref
    entry = _cover_store.get(ref[len(COVER_REF_PREFIX):])
    if entry is None or time.time() - entry["ts"] > STORE_TTL_SECONDS:
        return ""
    return entry["data"]


def _existing_by_url(url: str):
    """The already-imported entry for this link, or None.

    Runs before extraction so a duplicate reel does not cost a five-minute
    Whisper transcription first. A failing Notion query must not stop an
    import, so it degrades to "unknown" and the check at save time gets a
    second chance.
    """
    try:
        from modules import duplicates

        if not duplicates.enabled():
            return None
        return duplicates.find_by_url(url)
    except Exception as e:
        print(f"[WARN] Dublettenpruefung nicht moeglich: {e}")
        return None


@app.route("/")
def index():
    return render_template("index.html", shutdown_token=SHUTDOWN_TOKEN)


@app.route("/extract-stream")
def extract_stream():
    url = request.args.get("url", "").strip()
    yolo = request.args.get("yolo", "0") == "1"

    def generate():
        if not url:
            yield "data: ERROR:Bitte eine URL eingeben.\n\n"
            return

        try:
            from modules.extractor import detect_url_type, extract_content
            from modules.images import usable_image_urls, search_food_image
            from modules.ai_processor import extract_recipe

            url_type = detect_url_type(url)
            type_labels = {
                "youtube": "YouTube-Video",
                "tiktok": "TikTok-Video",
                "instagram": "Instagram-Post",
                "website": "Website",
            }
            label = type_labels.get(url_type, "Inhalt")

            # Ask this before extracting: a duplicate reel would otherwise cost
            # a full Whisper transcription before anyone notices.
            yield "data: STATUS:Prüfe, ob die Quelle schon in Notion liegt…\n\n"
            existing = _existing_by_url(url)
            if existing:
                yield (
                    "data: ERROR:Diese Quelle ist bereits importiert: "
                    f"{existing.get('titel') or 'ohne Titel'}. "
                    f"{existing.get('page_url', '')}\n\n"
                )
                return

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
                    from modules.cookies import cookie_hint_for

                    msg = (
                        "Kein verwertbarer Text gefunden. Mögliche Ursachen: "
                        "Der Post ist privat oder auf deinen Account beschränkt, "
                        "das Video hat keine Untertitel, oder die Transkription hat nichts erkannt."
                        + cookie_hint_for(url_type)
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

            # Walk the candidates until they actually return image bytes, so a
            # 404 maxresdefault or a logo-only og:image does not become the cover.
            yield "data: STATUS:Titelbild wird geprüft…\n\n"
            usable = usable_image_urls(content.get("image_candidates") or [], limit=4)
            if not usable:
                yield "data: STATUS:Kein brauchbares Bild gefunden – suche passendes Foto…\n\n"
                usable = usable_image_urls(search_food_image(recipe.get("titel", "")), limit=4)
            thumbnail_url = usable[0] if usable else ""
            print(f"[DEBUG] Titelbild: {thumbnail_url or '(keins)'} ({len(usable)} Kandidaten)")

            token = str(uuid.uuid4())
            _store_put(token, {
                "recipe": recipe,
                "thumbnail_url": thumbnail_url,
                "image_candidates": usable,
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
        from modules.extractor import extract_from_image
        from modules.images import usable_image_urls, search_food_image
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
        usable = usable_image_urls(search_food_image(recipe.get("titel", "")), limit=4)
        thumbnail_url = usable[0] if usable else ""

        token = str(uuid.uuid4())
        _store_put(token, {
            "recipe": recipe,
            "thumbnail_url": thumbnail_url,
            "image_candidates": usable,
            "source_url": "",
        })
        return {"token": token}

    except Exception as e:
        return {"error": str(e)}, 500


@app.route("/check-image")
def check_image():
    """Verify a hand-typed cover URL actually resolves to an image."""
    url = request.args.get("url", "").strip()
    if not url.lower().startswith(("http://", "https://")):
        return {"ok": False, "error": "Bitte eine vollständige http(s)-Adresse angeben."}, 400

    from modules.images import fetch_image

    image = fetch_image(url)
    if image is None:
        return {"ok": False, "error": "Unter dieser Adresse liegt kein ladbares Bild."}, 400
    return {"ok": True, "url": url, "size_kb": len(image["data"]) // 1024}


@app.route("/search-images")
def search_images():
    """Alternative cover photos for a dish name, on demand from the preview."""
    query = request.args.get("q", "").strip()
    if not query:
        return {"images": []}

    from modules.images import search_food_image, usable_image_urls

    return {"images": usable_image_urls(search_food_image(query), limit=6, max_attempts=12)}


@app.route("/cover-upload", methods=["POST"])
def cover_upload():
    """Accept an own cover photo and keep the bytes until the recipe is saved."""
    file = request.files.get("cover")
    if not file or not file.filename or not _allowed_image(file.filename):
        return {"error": "Ungültige Datei. Erlaubt: jpg, png, webp, heic"}, 400

    data = file.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        return {"error": f"Datei zu groß (max. {MAX_UPLOAD_BYTES // 1024 // 1024} MB)"}, 400

    from modules.images import looks_like_image

    content_type = (file.mimetype or "").split(";")[0].strip().lower()
    if not content_type.startswith("image/") or not looks_like_image(data):
        return {"error": "Die Datei ist kein gültiges Bild."}, 400

    ref = _cover_put({
        "data": data,
        "content_type": content_type,
        "filename": os.path.basename(file.filename)[:60],
    })
    return {"ref": ref, "size_kb": len(data) // 1024}


@app.route("/recipe-info")
def recipe_info():
    """Kurzinfo zu einem extrahierten Rezept – für die Freigabe-Liste."""
    data = _store_get(request.args.get("token", ""))
    if not data:
        return {"error": "Token abgelaufen oder ungültig."}, 404
    return {
        "titel": data["recipe"].get("titel", ""),
        "thumbnail_url": data.get("thumbnail_url", ""),
        "source_url": data.get("source_url", ""),
    }


@app.route("/preview")
def preview():
    token = request.args.get("token", "")
    data = _store_get(token)
    if not data:
        return redirect(url_for("index"))
    return render_template(
        "preview.html",
        diet_values=DIET_VALUES,
        kueche_options=taxonomy.KUECHE,
        gerichtstyp_options=taxonomy.GERICHTSTYP,
        ziel_options=taxonomy.ERNAEHRUNGSZIEL,
        hauptzutat_options=taxonomy.HAUPTZUTAT,
        zubereitungsart_options=taxonomy.ZUBEREITUNGSART,
        **data,
    )


def _save_to_notion(recipe: dict, cover, source_url: str) -> str:
    from modules.notion_writer import create_recipe_page

    return create_recipe_page(recipe, cover, source_url)


def _duplicate_response(error, is_json: bool):
    """A duplicate is a normal outcome, not a crash - say so plainly."""
    message = (
        f"Nicht importiert: {error}. "
        "Wenn du das trotzdem willst, lege den Eintrag in Notion von Hand an."
    )
    if is_json:
        return {"error": message, "duplicate": True, "existing_url": error.page_url}, 409
    return render_template("index.html", error=message)


@app.route("/save-yolo", methods=["POST"])
def save_yolo():
    """YOLO-Modus: Rezept direkt aus dem Store speichern ohne Vorschau."""
    from modules.duplicates import DuplicateRecipeError

    token = request.form.get("token", "")
    data = _store_pop(token)
    is_json = request.headers.get("Accept") == "application/json"
    if not data:
        if is_json:
            return {"error": "Token abgelaufen oder ungültig."}, 400
        return render_template("index.html", error="YOLO-Token abgelaufen oder ungültig. Bitte nochmal extrahieren.")

    try:
        notion_url = _save_to_notion(
            data["recipe"],
            data.get("thumbnail_url", ""),
            data["source_url"],
        )
    except DuplicateRecipeError as e:
        return _duplicate_response(e, is_json)
    except Exception as e:
        if is_json:
            return {"error": f"Fehler beim Speichern in Notion: {e}"}, 500
        return render_template("index.html", error=f"Fehler beim Speichern in Notion: {e}")

    if is_json:
        return {"notion_url": notion_url, "titel": data["recipe"].get("titel", "Rezept")}
    return render_template("success.html", notion_url=notion_url, titel=data["recipe"].get("titel", "Rezept"))


@app.route("/save", methods=["POST"])
def save():
    from modules.duplicates import DuplicateRecipeError

    is_json = request.headers.get("Accept") == "application/json"
    try:
        dauer_raw = request.form.get("dauer", "").strip()
        dauer = int(dauer_raw) if dauer_raw.isdigit() else 0

        recipe = {
            "titel": request.form.get("titel", ""),
            # An empty selection is meaningful: the ingredient list did not
            # allow a decision and the field stays open for review.
            "ernaehrung": request.form.get("ernaehrung", "").strip(),
            "kueche": request.form.get("kueche", "").strip(),
            "gerichtstyp": request.form.get("gerichtstyp", "").strip(),
            "ernaehrungsziel": request.form.getlist("ernaehrungsziel"),
            "hauptzutat": request.form.getlist("hauptzutat"),
            "zubereitungsart": request.form.getlist("zubereitungsart"),
            "dauer": dauer,
            "schwierigkeit": request.form.get("schwierigkeit", "Mittel"),
            "quellenhinweis": request.form.get("quellenhinweis", "").strip(),
            "zutaten": _split_lines(request.form.get("zutaten", "")),
            "zubereitung_kurz": _split_lines(request.form.get("zubereitung_kurz", "")),
            "zubereitung_ausfuehrlich": _split_paragraphs(request.form.get("zubereitung_ausfuehrlich", "")),
        }
        cover = _resolve_cover(request.form.get("thumbnail_url", ""))
        source_url = request.form.get("source_url", "")

        if not recipe["titel"].strip() or not recipe["zutaten"]:
            raise ValueError("Das Rezept braucht mindestens einen Titel und eine Zutat.")

        notion_url = _save_to_notion(recipe, cover, source_url)
    except DuplicateRecipeError as e:
        return _duplicate_response(e, is_json)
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
    if not secrets.compare_digest(request.form.get("token", ""), SHUTDOWN_TOKEN):
        return {"error": "Ungültiges Shutdown-Token."}, 403
    if request.remote_addr not in ("127.0.0.1", "::1"):
        return {"error": "Shutdown nur lokal erlaubt."}, 403
    os._exit(0)


if __name__ == "__main__":
    app.run(debug=False, port=5000)
