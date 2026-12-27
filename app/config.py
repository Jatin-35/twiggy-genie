"""All settings come from environment variables (see .env.example)."""
import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")


def _database_url() -> str:
    url = os.getenv("DATABASE_URL") or f"sqlite:///{(ROOT / 'twiggy.db').as_posix()}"
    # Hosts hand out postgres:// or postgresql://; SQLAlchemy needs the driver name.
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix):]
    return url


DATABASE_URL = _database_url()
PORT = int(os.getenv("PORT", "8000"))
COOKIE_SECURE = os.getenv("COOKIE_SECURE", "false").lower() == "true"
SIM_STEP_SECONDS = float(os.getenv("SIM_STEP_SECONDS", "20"))
DAILY_CHAT_LIMIT = int(os.getenv("DAILY_CHAT_LIMIT", "2000"))

LLM_API_KEY = os.getenv("LLM_API_KEY", "")
LLM_MODEL = os.getenv("LLM_MODEL", "")
LLM_FALLBACK_MODEL = os.getenv("LLM_FALLBACK_MODEL", "")  # same provider and key
LLM_BASE_URL = os.getenv("LLM_BASE_URL") or None
LLM_REASONING_EFFORT = os.getenv("LLM_REASONING_EFFORT") or None
VOICE_SPEAKER = os.getenv("VOICE_SPEAKER") or "simran_en_customer"  # a bulbul:v4-flash voice

# Business rules
CONFIRMATION_TTL_SECONDS = 10 * 60
HIGH_VALUE_LIMIT = 2000          # rupees; above this we ask twice
MINUTES_PER_KM = 3               # average city speed of 20 km/h
MAX_DELIVERY_KM = 30             # keeps orders inside one city
MAX_QUANTITY = 20
