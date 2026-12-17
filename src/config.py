import os

from dotenv import load_dotenv

load_dotenv()

GROQ_API_KEY = os.getenv("GROQ_API_KEY", "")
RAPIDAPI_KEY = os.getenv("RAPIDAPI_KEY", "")
# Optional fallback source; left empty (or as the .env placeholder) means the fallback is skipped
JOBSPIPE_API_KEY = os.getenv("JOBSPIPE_API_KEY", "").strip()
if JOBSPIPE_API_KEY.startswith("PASTE_"):
    JOBSPIPE_API_KEY = ""
# Adzuna was the original jobs source; no longer used
ADZUNA_APP_ID = os.getenv("ADZUNA_APP_ID", "")
ADZUNA_APP_KEY = os.getenv("ADZUNA_APP_KEY", "")
DATABASE_URL = os.getenv("DATABASE_URL", "")
GROQ_MODEL = os.getenv("GROQ_MODEL") or "llama-3.3-70b-versatile"
GROQ_FAST_MODEL = os.getenv("GROQ_FAST_MODEL") or "llama-3.1-8b-instant"

# No single key is required any more: JSearch (RAPIDAPI_KEY) and JobsPipe (JOBSPIPE_API_KEY) are each optional,
# and without GROQ_API_KEY every step uses its rule-based fallback. A run needs at least one job source.
REQUIRED_KEYS = ()
JOB_SOURCE_KEYS = ("RAPIDAPI_KEY", "JOBSPIPE_API_KEY")


def has_key(name):
    """True if the key is set to a real value (blank and "PASTE_..." placeholders don't count). Read at call time."""
    value = os.getenv(name, "").strip()
    return bool(value) and not value.startswith("PASTE_")


def setup_problem():
    """Why a run can't start, or None. Only a missing job source stops it."""
    if not any(has_key(k) for k in JOB_SOURCE_KEYS):
        return "No job source is set up: add JOBSPIPE_API_KEY or RAPIDAPI_KEY to the environment."
    return None


def get_required(name):
    """Return an env value, or fail with a clear message if it's not set."""
    value = os.getenv(name, "").strip()
    if not value:
        raise RuntimeError(f"Missing {name}. Set it in your .env file (see .env.example).")
    return value
