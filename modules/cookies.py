"""Health check for the yt-dlp cookie file.

Instagram and TikTok need a logged-in session for anything that is not fully
public. Without it yt-dlp returns no text and the app used to blame the post
("Kein verwertbarer Text gefunden") instead of the missing cookies.

Only domains and expiry timestamps are read here. Cookie values are never
parsed, logged or returned.
"""

import os
import time

# Domains that actually matter for this app
RELEVANT_DOMAINS = ("instagram.com", "tiktok.com", "youtube.com")

STATE_DISABLED = "disabled"
STATE_MISSING = "missing"
STATE_UNREADABLE = "unreadable"
STATE_MALFORMED = "malformed"
STATE_EMPTY = "empty"
STATE_EXPIRED = "expired"
STATE_OK = "ok"


def cookie_status() -> dict:
    """Describe the configured cookie source without exposing any values."""
    browser = os.getenv("YTDLP_COOKIES_BROWSER", "").strip().lower()
    path = os.getenv("YTDLP_COOKIES_FILE", "").strip()

    if not path and not browser:
        return {
            "state": STATE_DISABLED,
            "ok": False,
            "message": (
                "Keine Cookie-Quelle konfiguriert. Oeffentliche Posts funktionieren, "
                "private oder eingeschraenkte nicht."
            ),
        }

    if not path:
        return {
            "state": STATE_OK,
            "ok": True,
            "source": f"Browser: {browser}",
            "message": f"Cookies werden direkt aus {browser} gelesen.",
        }

    if not os.path.exists(path):
        return {
            "state": STATE_MISSING,
            "ok": False,
            "path": path,
            "message": (
                f"Die Cookie-Datei '{path}' existiert nicht. "
                "Erzeuge sie mit cookies_export.bat."
            ),
        }

    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            lines = f.readlines()
    except OSError as e:
        return {
            "state": STATE_UNREADABLE,
            "ok": False,
            "path": path,
            "message": f"Cookie-Datei '{path}' ist nicht lesbar: {e}",
        }

    summary = _summarize(lines)

    if summary["total"] == 0 and not summary["netscape_header"]:
        return {
            "state": STATE_MALFORMED,
            "ok": False,
            "path": path,
            "message": (
                f"'{path}' sieht nicht wie eine Netscape-Cookie-Datei aus. "
                "Erzeuge sie neu mit cookies_export.bat."
            ),
        }

    if not summary["domains"]:
        return {
            "state": STATE_EMPTY,
            "ok": False,
            "path": path,
            "message": (
                f"In '{path}' stehen keine Cookies fuer Instagram, TikTok oder YouTube. "
                "Melde dich im Browser bei der Seite an und exportiere neu."
            ),
        }

    if summary["live_domains"]:
        return {
            "state": STATE_OK,
            "ok": True,
            "path": path,
            "domains": sorted(summary["live_domains"]),
            "message": (
                f"Cookies vorhanden fuer: {', '.join(sorted(summary['live_domains']))}."
            ),
        }

    return {
        "state": STATE_EXPIRED,
        "ok": False,
        "path": path,
        "domains": sorted(summary["domains"]),
        "message": (
            f"Die Cookies in '{path}' fuer {', '.join(sorted(summary['domains']))} "
            "sind abgelaufen. Exportiere sie neu mit cookies_export.bat."
        ),
    }


def _summarize(lines: list[str]) -> dict:
    """Count cookies per relevant domain and note which are still valid."""
    now = time.time()
    domains: set[str] = set()
    live_domains: set[str] = set()
    total = 0
    netscape_header = False

    for line in lines:
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith("#"):
            if "netscape" in stripped.lower() and "http cookie file" in stripped.lower():
                netscape_header = True
            continue

        fields = line.rstrip("\n").split("\t")
        if len(fields) < 7:
            continue
        total += 1

        host = fields[0].lstrip(".").lower()
        matched = next((d for d in RELEVANT_DOMAINS if host.endswith(d)), None)
        if not matched:
            continue

        domains.add(matched)
        # Field 4 is the expiry; 0 means a session cookie, which is still usable
        try:
            expiry = float(fields[4])
        except ValueError:
            continue
        if expiry == 0 or expiry > now:
            live_domains.add(matched)

    return {
        "total": total,
        "domains": domains,
        "live_domains": live_domains,
        "netscape_header": netscape_header,
    }


def cookie_hint_for(url_type: str) -> str:
    """Extra sentence for error messages on platforms that need a login."""
    if url_type not in ("instagram", "tiktok"):
        return ""
    status = cookie_status()
    if status["ok"]:
        return (
            " Cookies sind konfiguriert - falls der Post privat ist, muss der "
            "angemeldete Account ihn sehen duerfen."
        )
    return f" Cookie-Problem: {status['message']}"
