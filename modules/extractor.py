import os
import re
import tempfile
import urllib.parse

import requests
import trafilatura
from bs4 import BeautifulSoup

WHISPER_MODEL_SIZE_DEFAULT = "small"
WHISPER_LANGUAGE_DEFAULT = ""  # leer = Sprache automatisch erkennen

_whisper_model = None


def _get_whisper_model():
    global _whisper_model
    if _whisper_model is None:
        from faster_whisper import WhisperModel
        model_size = os.getenv("WHISPER_MODEL_SIZE", WHISPER_MODEL_SIZE_DEFAULT)
        _whisper_model = WhisperModel(model_size, device="cpu", compute_type="int8")
    return _whisper_model


def detect_url_type(url: str) -> str:
    parsed = urllib.parse.urlparse(url)
    host = parsed.netloc.lower()
    if "youtube.com" in host or "youtu.be" in host:
        return "youtube"
    if "tiktok.com" in host:
        return "tiktok"
    if "instagram.com" in host:
        return "instagram"
    return "website"


def extract_content(url: str) -> dict:
    url_type = detect_url_type(url)
    if url_type == "youtube":
        return extract_youtube(url)
    if url_type in ("tiktok", "instagram"):
        return extract_tiktok_instagram(url)
    return extract_website(url)


def _youtube_video_id(url: str) -> str | None:
    parsed = urllib.parse.urlparse(url)
    if "youtu.be" in parsed.netloc:
        return parsed.path.lstrip("/").split("?")[0]
    qs = urllib.parse.parse_qs(parsed.query)
    return qs.get("v", [None])[0]


def _youtube_transcript(video_id: str) -> str:
    """Fetch YouTube captions.

    youtube-transcript-api 1.x replaced the old static `get_transcript` with an
    instance-based `fetch`. Both are supported here so the caption path keeps
    working across versions instead of silently falling through to Whisper.
    """
    if not video_id:
        return ""
    try:
        from youtube_transcript_api import YouTubeTranscriptApi
    except ImportError as e:
        print(f"[WARN] youtube-transcript-api nicht verfuegbar: {e}")
        return ""

    languages = ["de", "en"]
    try:
        if hasattr(YouTubeTranscriptApi, "fetch"):
            fetched = YouTubeTranscriptApi().fetch(video_id, languages=languages)
            return " ".join(snippet.text for snippet in fetched)
        entries = YouTubeTranscriptApi.get_transcript(video_id, languages=languages)
        return " ".join(entry["text"] for entry in entries)
    except Exception as e:
        print(f"[INFO] Keine YouTube-Untertitel ({type(e).__name__}) - Whisper uebernimmt.")
        return ""


def extract_youtube(url: str) -> dict:
    import yt_dlp

    from modules.images import youtube_thumbnail_candidates

    video_id = _youtube_video_id(url)
    candidates = youtube_thumbnail_candidates(video_id)

    transcript_text = _youtube_transcript(video_id)

    ydl_opts = {"quiet": True, "skip_download": True, "no_warnings": True}
    meta_text = ""
    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        try:
            info = ydl.extract_info(url, download=False)
            title = info.get("title", "")
            description = info.get("description", "")
            meta_text = f"{title}\n\n{description}"
            if info.get("thumbnail"):
                candidates.append(info["thumbnail"])
        except Exception as e:
            print(f"[WARN] yt-dlp Metadaten fehlgeschlagen: {e}")

    if not transcript_text:
        transcript_text = _download_and_transcribe(url)

    combined = f"{meta_text}\n\n{transcript_text}".strip()
    return {
        "text": combined,
        "structured": None,
        "thumbnail_url": candidates[0] if candidates else "",
        "image_candidates": candidates,
        "source_url": url,
    }


class _YdlLogger:
    """Custom yt-dlp logger that captures cookie errors for fallback handling."""
    def __init__(self):
        self.cookie_error = False

    def debug(self, msg):
        pass

    def warning(self, msg):
        pass

    def error(self, msg):
        if "cookie" in msg.lower():
            self.cookie_error = True


def _ydl_cookie_opts() -> dict:
    """Return yt-dlp cookie options based on env config.

    A configured but broken cookie file used to fail silently, which showed up
    much later as "kein verwertbarer Text".
    """
    from modules.cookies import cookie_status

    browser = os.getenv("YTDLP_COOKIES_BROWSER", "").strip().lower()
    cookiefile = os.getenv("YTDLP_COOKIES_FILE", "").strip()

    status = cookie_status()
    if not status["ok"] and status["state"] != "disabled":
        print(f"[WARN] {status['message']}")

    if cookiefile and os.path.exists(cookiefile):
        return {"cookiefile": cookiefile}
    if browser:
        return {"cookiesfrombrowser": (browser,)}
    return {}


def _ydl_extract_info(ydl_opts: dict, url: str):
    """Try yt-dlp extract_info with cookies; retry without cookies on cookie DB errors."""
    import yt_dlp

    logger = _YdlLogger()
    opts_with_logger = {**ydl_opts, "logger": logger}

    with yt_dlp.YoutubeDL(opts_with_logger) as ydl:
        try:
            return ydl.extract_info(url, download=False)
        except Exception:
            pass

    if logger.cookie_error:
        # Browser cookie DB locked (browser is open) – retry without cookies
        fallback_opts = {k: v for k, v in opts_with_logger.items()
                        if k not in ("cookiesfrombrowser", "cookiefile")}
        with yt_dlp.YoutubeDL(fallback_opts) as ydl:
            try:
                return ydl.extract_info(url, download=False)
            except Exception:
                pass

    return None


def extract_tiktok_instagram(url: str) -> dict:
    ydl_opts = {
        "quiet": True,
        "skip_download": True,
        "no_warnings": True,
        "writesubtitles": True,
        "writeautomaticsub": True,
        "subtitleslangs": ["de", "en"],
        **_ydl_cookie_opts(),
    }

    transcript_text = ""
    thumbnail_url = ""
    meta_text = ""

    info = _ydl_extract_info(ydl_opts, url)
    if info:
        try:
            title = info.get("title", "")
            description = info.get("description", "")
            meta_text = f"{title}\n\n{description}"
            thumbnail_url = info.get("thumbnail", "")

            subtitles = info.get("subtitles", {}) or {}
            auto_captions = info.get("automatic_captions", {}) or {}
            all_subs = {**auto_captions, **subtitles}
            for lang in ["de", "en"]:
                if lang in all_subs:
                    for entry in all_subs[lang]:
                        if entry.get("ext") in ("vtt", "srt", "json3"):
                            sub_url = entry.get("url", "")
                            if sub_url:
                                try:
                                    r = requests.get(sub_url, timeout=10)
                                    transcript_text = _clean_subtitle_text(r.text)
                                except Exception:
                                    pass
                            break
                if transcript_text:
                    break
        except Exception:
            pass

    if not transcript_text:
        transcript_text = _download_and_transcribe(url)

    combined = f"{meta_text}\n\n{transcript_text}".strip()
    return {
        "text": combined,
        "structured": None,
        "thumbnail_url": thumbnail_url,
        "image_candidates": [thumbnail_url] if thumbnail_url else [],
        "source_url": url,
    }


def extract_website(url: str) -> dict:
    from modules.images import USER_AGENT
    from modules.recipe_schema import extract_schema_recipe

    try:
        response = requests.get(url, timeout=20, headers={"User-Agent": USER_AGENT})
        html = response.text
    except requests.exceptions.Timeout:
        raise RuntimeError("Die Website hat nicht rechtzeitig geantwortet (Timeout nach 20 Sekunden).")
    except Exception as e:
        raise RuntimeError(f"Website konnte nicht geladen werden: {e}")

    # Most recipe sites ship the recipe as schema.org JSON-LD. Reading it beats
    # asking a model to reconstruct amounts and steps from scraped prose.
    structured = extract_schema_recipe(html)

    text = trafilatura.extract(html) or ""
    if structured:
        # Keep a text rendering too, as a fallback for the classification prompt
        text = _structured_as_text(structured) or text

    soup = BeautifulSoup(html, "lxml")
    candidates = []
    if structured and structured.get("bild"):
        candidates.append(structured["bild"])
    candidates.extend(_meta_images(soup))
    candidates = list(dict.fromkeys(candidates))  # the JSON-LD and og:image often match

    return {
        "text": text,
        "structured": structured,
        "thumbnail_url": candidates[0] if candidates else "",
        "image_candidates": candidates,
        "source_url": url,
    }


def _meta_images(soup) -> list[str]:
    """og:image / twitter:image URLs in document order."""
    found = []
    for attrs in (
        {"property": "og:image"},
        {"property": "og:image:secure_url"},
        {"name": "og:image"},
        {"name": "twitter:image"},
        {"property": "twitter:image"},
    ):
        for tag in soup.find_all("meta", attrs=attrs):
            content = (tag.get("content") or "").strip()
            if content.startswith("http") and content not in found:
                found.append(content)
    return found


def _structured_as_text(structured: dict) -> str:
    parts = [structured.get("titel", ""), structured.get("beschreibung", "")]
    parts.append("Zutaten:\n" + "\n".join(structured.get("zutaten", [])))
    parts.append("Zubereitung:\n" + "\n".join(structured.get("schritte", [])))
    return "\n\n".join(p for p in parts if p.strip())


def extract_from_image(image_path: str) -> dict:
    """Use Ollama vision model to extract recipe text from an uploaded image."""
    import base64

    with open(image_path, "rb") as f:
        image_b64 = base64.b64encode(f.read()).decode()

    ollama_host = os.getenv("OLLAMA_HOST", "http://localhost:11434")
    vision_model = os.getenv("OLLAMA_VISION_MODEL", "qwen2.5vl:7b")

    payload = {
        "model": vision_model,
        "stream": False,
        "messages": [{
            "role": "user",
            "content": (
                "Lies den gesamten Text auf diesem Bild wortwörtlich ab und gib ihn vollständig wieder. "
                "Schreibe ALLES was du lesen kannst: Rezeptname, Zutaten mit Mengen, alle Zubereitungsschritte. "
                "Erfinde nichts – gib nur wieder was tatsächlich auf dem Bild steht. "
                "Wenn Text schwer lesbar ist, gib ihn trotzdem so gut wie möglich wieder."
            ),
            "images": [image_b64],
        }],
    }

    try:
        r = requests.post(f"{ollama_host}/api/chat", json=payload, timeout=600)
    except requests.exceptions.Timeout:
        raise RuntimeError(
            f"Vision-Modell '{vision_model}' hat nicht rechtzeitig geantwortet."
        ) from None
    except requests.exceptions.ConnectionError:
        raise RuntimeError("Ollama läuft nicht. Starte Ollama mit: ollama serve") from None

    # A missing model returns 404 - say so instead of a bare HTTPError
    if r.status_code == 404:
        raise RuntimeError(
            f"Ollama kennt das Vision-Modell '{vision_model}' nicht. "
            f"Hole es mit: ollama pull {vision_model}"
        )
    if r.status_code >= 400:
        raise RuntimeError(f"Ollama-Fehler {r.status_code}: {r.text[:300]}")

    description = r.json().get("message", {}).get("content", "")
    if len(description.strip()) < 40:
        raise RuntimeError(
            f"Das Vision-Modell '{vision_model}' konnte auf dem Foto keinen Text lesen. "
            "Probiere ein schärferes Foto oder ein stärkeres Modell "
            "(OLLAMA_VISION_MODEL=qwen2.5vl:7b)."
        )

    return {
        "text": description,
        "structured": None,
        "thumbnail_url": "",
        "image_candidates": [],
        "source_url": "",
    }


def _clean_subtitle_text(raw: str) -> str:
    text = re.sub(r"\d{2}:\d{2}[\d:,.]*\s*-->\s*\d{2}:\d{2}[\d:,.]*", "", raw)
    text = re.sub(r"<[^>]+>", "", text)
    text = re.sub(r"WEBVTT.*?\n", "", text)
    lines = []
    seen = set()
    for line in text.splitlines():
        line = line.strip()
        if line and line not in seen and not line.isdigit():
            seen.add(line)
            lines.append(line)
    return " ".join(lines)


def _download_and_transcribe(url: str) -> str:
    import yt_dlp

    with tempfile.TemporaryDirectory() as tmpdir:
        audio_path = os.path.join(tmpdir, "audio.%(ext)s")
        base_opts = {
            "quiet": True,
            "no_warnings": True,
            "format": "bestaudio/best",
            "outtmpl": audio_path,
            "postprocessors": [{
                "key": "FFmpegExtractAudio",
                "preferredcodec": "mp3",
                "preferredquality": "128",
            }],
        }
        logger = _YdlLogger()
        ydl_opts = {**base_opts, **_ydl_cookie_opts(), "logger": logger}
        final_path = os.path.join(tmpdir, "audio.mp3")

        downloaded = False
        try:
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                ydl.download([url])
            downloaded = True
        except Exception:
            pass

        if not downloaded and logger.cookie_error:
            # Retry without cookies
            fallback_opts = {**base_opts, "logger": logger}
            try:
                with yt_dlp.YoutubeDL(fallback_opts) as ydl:
                    ydl.download([url])
                downloaded = True
            except Exception:
                pass

        if not downloaded:
            return ""

        if not os.path.exists(final_path):
            for f in os.listdir(tmpdir):
                if f.startswith("audio."):
                    final_path = os.path.join(tmpdir, f)
                    break
            else:
                return ""

        return _transcribe_audio(final_path)


def _transcribe_audio(path: str) -> str:
    try:
        model = _get_whisper_model()
        language = os.getenv("WHISPER_LANGUAGE", WHISPER_LANGUAGE_DEFAULT).strip().lower()
        # An empty setting lets Whisper detect the language. Forcing "de" on an
        # English clip produces confident nonsense.
        if language in ("", "auto"):
            language = None
        segments, info = model.transcribe(path, language=language, beam_size=5)
        text = " ".join(seg.text.strip() for seg in segments)
        print(f"[INFO] Whisper: Sprache={getattr(info, 'language', '?')}, {len(text)} Zeichen")
        return text
    except Exception:
        return ""
