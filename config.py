"""Zentrale Einstellungen. Werte kommen aus config.env (siehe config.env.example)."""
import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / "config.env")


def _get(name, default=None, cast=str):
    val = os.getenv(name)
    if val is None or val.strip() == "":
        return default
    return cast(val.strip())


# --- Telegram ---
TELEGRAM_TOKEN = "".join((_get("TELEGRAM_TOKEN") or "").split()) or None
TELEGRAM_CHAT_ID = _get("TELEGRAM_CHAT_ID", cast=int)

# --- Google Drive ---
GOOGLE_SERVICE_ACCOUNT_FILE = _get("GOOGLE_SERVICE_ACCOUNT_FILE", str(BASE_DIR / "service_account.json"))
DRIVE_FOLDER_ID = _get("DRIVE_FOLDER_ID")          # ID des BTS-Ordners (aus der Drive-URL)
DRIVE_FOLDER_NAME = _get("DRIVE_FOLDER_NAME", "BTS")  # Fallback: Suche nach Name
CHECK_INTERVAL_MIN = _get("CHECK_INTERVAL_MIN", 10, int)

# --- Claude ---
ANTHROPIC_API_KEY = "".join((_get("ANTHROPIC_API_KEY") or "").split()) or None  # Leerzeichen/Umbrüche raus
CLAUDE_MODEL = _get("CLAUDE_MODEL", "claude-opus-5-5")

# --- Schnitt ---
REELS_PER_FOLDER = _get("REELS_PER_FOLDER", 2, int)      # 1–3
REEL_MIN_SEC = _get("REEL_MIN_SEC", 15, float)
REEL_MAX_SEC = _get("REEL_MAX_SEC", 30, float)
WHISPER_MODEL = _get("WHISPER_MODEL", "small")           # tiny / base / small
WHISPER_ENABLED = _get("WHISPER_ENABLED", "1") == "1"
LOGO_FILE = _get("LOGO_FILE", str(BASE_DIR / "assets" / "logo.png"))
FONT_NAME = _get("FONT_NAME", "Inter")
FONT_DIR = _get("FONT_DIR", str(BASE_DIR / "assets" / "fonts"))
ACCENT_COLOR = _get("ACCENT_COLOR", "BF6FED")            # Hex ohne #, für Hook-Text
WATERMARK_TEXT = _get("WATERMARK_TEXT", "@dreamsprod1")  # nur genutzt, wenn kein Logo da ist

# --- Instagram (Instagram API mit Instagram-Login) ---
# Meta-/Instagram-Tokens bestehen nur aus Buchstaben und Zahlen – beim Kopieren (iPad) rutschen oft
# unsichtbare Zeichen mit rein (Leerzeichen, Zeilenumbruch, verstecktes Trennzeichen). Die werden entfernt.
IG_ACCESS_TOKEN = "".join(ch for ch in (_get("IG_ACCESS_TOKEN") or "") if ch.isascii() and ch.isalnum()) or None
IG_USER_ID = "".join(ch for ch in (_get("IG_USER_ID") or "") if ch.isdigit()) or None
IG_API_VERSION = _get("IG_API_VERSION", "v23.0")

# --- TikTok (Content Posting API) ---
TIKTOK_CLIENT_KEY = _get("TIKTOK_CLIENT_KEY")
TIKTOK_CLIENT_SECRET = _get("TIKTOK_CLIENT_SECRET")
TIKTOK_REDIRECT_URI = _get("TIKTOK_REDIRECT_URI")
TIKTOK_PRIVACY = _get("TIKTOK_PRIVACY", "SELF_ONLY")     # nach App-Prüfung: PUBLIC_TO_EVERYONE

# --- Speicher ---
WORK_DIR = Path(_get("WORK_DIR", str(BASE_DIR / "work")))
DB_FILE = Path(_get("DB_FILE", str(BASE_DIR / "state.db")))

VIDEO_EXTS = (".mov", ".mp4", ".m4v", ".avi", ".mkv")
