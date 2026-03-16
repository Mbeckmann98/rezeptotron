import os
import re
import tempfile
import urllib.parse

import requests
import trafilatura
from bs4 import BeautifulSoup

WHISPER_MODEL_SIZE_DEFAULT = "base"
WHISPER_LANGUAGE_DEFAULT = "de"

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


def search_fallback_image(query: str) -> str:
    """Search DuckDuckGo Images for a food photo based on recipe title."""
    try:
        headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
        r = requests.get(
            "https://duckduckgo.com/",
            params={"q": f"{query} Rezept Gericht"},
            headers=headers,
            timeout=10,
        )
        vqd_match = (
            re.search(r'vqd="([^"]+)"', r.text)
            or re.search(r"vqd='([^']+)'", r.text)
            or re.search(r"vqd=([\d-]+)", r.text)
        )
        if not vqd_match:
            return ""
        vqd = vqd_match.group(1)

        r2 = requests.get(
            "https://duckduckgo.com/i.js",
            params={"l": "de-de", "o": "json", "q": f"{query} Rezept", "vqd": vqd, "f": ",,,,,", "p": "1"},
            headers={**headers, "Referer": "https://duckduckgo.com/"},
            timeout=10,
        )
        results = r2.json().get("results", [])
        if results:
            return results[0].get("image", "")
    except Exception:
        pass
    return ""


def _youtube_video_id(url: str) -> str | None:
    parsed = urllib.parse.urlparse(url)
    if "youtu.be" in parsed.netloc:
        return parsed.path.lstrip("/").split("?")[0]
    qs = urllib.parse.parse_qs(parsed.query)
    return qs.get("v", [None])[0]


def extract_youtube(url: str) -> dict:
    import yt_dlp
    from youtube_transcript_api import YouTubeTranscriptApi, NoTranscriptFound, TranscriptsDisabled

    video_id = _youtube_video_id(url)
    thumbnail_url = f"https://img.youtube.com/vi/{video_id}/maxresdefault.jpg" if video_id else ""

    transcript_text = ""
    if video_id:
        try:
            transcript = YouTubeTranscriptApi.get_transcript(video_id, languages=["de", "en"])
            transcript_text = " ".join(entry["text"] for entry in transcript)
        except (NoTranscriptFound, TranscriptsDisabled):
            pass
        except Exception:
            pass

    ydl_opts = {"quiet": True, "skip_download": True, "no_warnings": True}
    meta_text = ""
    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        try:
            info = ydl.extract_info(url, download=False)
            title = info.get("title", "")
            description = info.get("description", "")
            meta_text = f"{title}\n\n{description}"
            if not thumbnail_url and info.get("thumbnail"):
                thumbnail_url = info["thumbnail"]
        except Exception:
            pass

    if not transcript_text:
        transcript_text = _download_and_transcribe(url)

    combined = f"{meta_text}\n\n{transcript_text}".strip()
    return {"text": combined, "thumbnail_url": thumbnail_url, "source_url": url}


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
    """Return yt-dlp cookie options based on env config."""
    browser = os.getenv("YTDLP_COOKIES_BROWSER", "").strip().lower()
    cookiefile = os.getenv("YTDLP_COOKIES_FILE", "").strip()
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
    return {"text": combined, "thumbnail_url": thumbnail_url, "source_url": url}


def extract_website(url: str) -> dict:
    try:
        response = requests.get(url, timeout=15, headers={"User-Agent": "Mozilla/5.0"})
        html = response.text
    except requests.exceptions.Timeout:
        raise RuntimeError("Die Website hat nicht rechtzeitig geantwortet (Timeout nach 15 Sekunden).")
    except Exception as e:
        raise RuntimeError(f"Website konnte nicht geladen werden: {e}")

    text = trafilatura.extract(html) or ""

    thumbnail_url = ""
    soup = BeautifulSoup(html, "lxml")
    og_image = soup.find("meta", property="og:image") or soup.find("meta", attrs={"name": "og:image"})
    if og_image and og_image.get("content"):
        thumbnail_url = og_image["content"]

    return {"text": text, "thumbnail_url": thumbnail_url, "source_url": url}


def extract_from_image(image_path: str) -> dict:
    """Use Ollama vision model to extract recipe text from an uploaded image."""
    import base64

    with open(image_path, "rb") as f:
        image_b64 = base64.b64encode(f.read()).decode()

    ollama_host = os.getenv("OLLAMA_HOST", "http://localhost:11434")
    vision_model = os.getenv("OLLAMA_VISION_MODEL", "llava")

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
        r = requests.post(f"{ollama_host}/api/chat", json=payload, timeout=300)
        r.raise_for_status()
    except requests.exceptions.Timeout:
        raise RuntimeError(
            f"Vision-Modell '{vision_model}' hat nicht rechtzeitig geantwortet. "
            "Stelle sicher dass das Modell lokal verfügbar ist: "
            f"ollama pull {vision_model}"
        )
    except requests.exceptions.ConnectionError:
        raise RuntimeError("Ollama läuft nicht. Starte Ollama mit: ollama serve")
    description = r.json().get("message", {}).get("content", "")

    return {"text": description, "thumbnail_url": "", "source_url": ""}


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
        language = os.getenv("WHISPER_LANGUAGE", WHISPER_LANGUAGE_DEFAULT)
        segments, _ = model.transcribe(path, language=language, beam_size=5)
        return " ".join(seg.text.strip() for seg in segments)
    except Exception:
        return ""
