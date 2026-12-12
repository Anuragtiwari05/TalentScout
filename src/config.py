import os

from dotenv import load_dotenv

load_dotenv()

GROQ_API_KEY = os.getenv("GROQ_API_KEY", "")
RAPIDAPI_KEY = os.getenv("RAPIDAPI_KEY", "")
# Adzuna was the original jobs source; no longer used
ADZUNA_APP_ID = os.getenv("ADZUNA_APP_ID", "")
ADZUNA_APP_KEY = os.getenv("ADZUNA_APP_KEY", "")
DATABASE_URL = os.getenv("DATABASE_URL", "")
GROQ_MODEL = os.getenv("GROQ_MODEL") or "llama-3.3-70b-versatile"
GROQ_FAST_MODEL = os.getenv("GROQ_FAST_MODEL") or "llama-3.1-8b-instant"

# Keys the agent can't run without
REQUIRED_KEYS = ("GROQ_API_KEY", "RAPIDAPI_KEY")


def get_required(name):
    """Return an env value, or fail with a clear message if it's not set."""
    value = os.getenv(name, "").strip()
    if not value:
        raise RuntimeError(f"Missing {name}. Set it in your .env file (see .env.example).")
    return value
