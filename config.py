"""Central configuration. Everything tunable comes from environment variables / .env."""
from __future__ import annotations

import os
import secrets
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

DATA_DIR = Path(os.getenv("DATA_DIR", BASE_DIR / "data"))
DATA_DIR.mkdir(parents=True, exist_ok=True)
FRONTEND_DIR = BASE_DIR / "frontend"


def _env(name: str, default: str = "") -> str:
    return os.getenv(name, default).strip()


def _env_int(name: str, default: int) -> int:
    try:
        return int(_env(name, str(default)))
    except ValueError:
        return default


def _load_secret_key() -> str:
    """Use SECRET_KEY when provided; otherwise create one once and persist it,
    so sessions survive restarts in development without an insecure default."""
    configured = _env("SECRET_KEY")
    if configured:
        return configured
    key_file = DATA_DIR / ".secret_key"
    if key_file.exists():
        stored = key_file.read_text(encoding="utf-8").strip()
        if stored:
            return stored
    generated = secrets.token_urlsafe(48)
    key_file.write_text(generated, encoding="utf-8")
    try:
        key_file.chmod(0o600)
    except OSError:
        pass
    return generated


# --- Core ---------------------------------------------------------------
APP_NAME = "Dociqen AI"
BASE_URL = (_env("BASE_URL") or _env("RENDER_EXTERNAL_URL") or "http://localhost:8000").rstrip("/")
SECRET_KEY = _load_secret_key()
_raw_db_url = _env("DATABASE_URL", f"sqlite:///{(DATA_DIR / 'dociqen.db').as_posix()}")
DATABASE_URL = "postgresql://" + _raw_db_url[len("postgres://"):] if _raw_db_url.startswith("postgres://") else _raw_db_url
ACCESS_TOKEN_MINUTES = _env_int("ACCESS_TOKEN_MINUTES", 60 * 24 * 7)

# --- Google OAuth ---------------------------------------------------------
GOOGLE_CLIENT_ID = _env("GOOGLE_CLIENT_ID")
GOOGLE_CLIENT_SECRET = _env("GOOGLE_CLIENT_SECRET")
GOOGLE_REDIRECT_URI = _env("GOOGLE_REDIRECT_URI", f"{BASE_URL}/auth/google/callback")
GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_USERINFO_URL = "https://www.googleapis.com/oauth2/v3/userinfo"

# --- LLM (Groq) -----------------------------------------------------------
GROQ_API_KEY = _env("GROQ_API_KEY")
GROQ_MODEL = _env("GROQ_MODEL", "llama-3.3-70b-versatile")
GROQ_BASE_URL = _env("GROQ_BASE_URL", "https://api.groq.com/openai/v1").rstrip("/")
MAX_CONTEXT_CHARS = _env_int("MAX_CONTEXT_CHARS", 9000)
HISTORY_MESSAGES = _env_int("HISTORY_MESSAGES", 8)

# --- Uploads / OCR --------------------------------------------------------
MAX_UPLOAD_BYTES = _env_int("MAX_UPLOAD_MB", 25) * 1024 * 1024
ALLOWED_EXTENSIONS = {".pdf", ".docx", ".txt", ".png", ".jpg", ".jpeg"}
MAX_DOCS_PER_THREAD = _env_int("MAX_DOCS_PER_THREAD", 10)
OCR_PROVIDER = _env("OCR_PROVIDER", "ocr_space").lower()  # ocr_space | tesseract
OCR_SPACE_API_KEY = _env("OCR_SPACE_API_KEY")
OCR_SPACE_ENGINE = _env("OCR_SPACE_ENGINE", "2")
OCR_SPACE_MAX_BYTES = _env_int("OCR_SPACE_MAX_BYTES", 1_000_000)  # free tier limit is 1 MB
OCR_LANGUAGE = _env("OCR_LANGUAGE", "eng")
OCR_MAX_PAGES = _env_int("OCR_MAX_PAGES", 20)
TESSERACT_CMD = _env("TESSERACT_CMD")

# --- Retrieval ------------------------------------------------------------
EMBEDDING_BACKEND = _env("EMBEDDING_BACKEND", "hash").lower()  # hash | sbert
SBERT_MODEL = _env("SBERT_MODEL", "sentence-transformers/all-MiniLM-L6-v2")
CHUNK_SIZE = _env_int("CHUNK_SIZE", 900)
CHUNK_OVERLAP = _env_int("CHUNK_OVERLAP", 150)
TOP_K = _env_int("TOP_K", 6)

# --- Web search -----------------------------------------------------------
TAVILY_API_KEY = _env("TAVILY_API_KEY")
WEB_RESULTS = _env_int("WEB_RESULTS", 6)
