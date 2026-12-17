"""Run history in Postgres, for trends between runs. Everything here is skipped when DATABASE_URL isn't set,
and a database error only logs a warning: history is a nice-to-have, never a reason for a run to fail."""
import logging
import re

from src.config import DATABASE_URL

log = logging.getLogger(__name__)

LOCATION_ALIASES = {
    "bengaluru": "bangalore", "gurugram": "gurgaon", "bombay": "mumbai", "new delhi": "delhi",
    "madras": "chennai", "calcutta": "kolkata", "nyc": "new york", "new york city": "new york",
}
_SCHEMA = [
    """CREATE TABLE IF NOT EXISTS runs (
        id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
        created_at timestamptz NOT NULL DEFAULT now(),
        role_norm text NOT NULL,
        location_norm text NOT NULL,
        postings int,
        median_salary double precision,
        currency text,
        disclosed_share double precision,
        outlook text,
        top_skills jsonb,
        telemetry jsonb
    )""",
    "CREATE INDEX IF NOT EXISTS runs_role_location ON runs (role_norm, location_norm, created_at DESC)",
]
_table_ready = False


def normalise_role(text):
    return " ".join(re.sub(r"[^\w\s+#]", " ", (text or "").lower()).split())


def normalise_location(text):
    """City only, lowercase, common renames merged: "Bengaluru, Karnataka" -> "bangalore"."""
    city = " ".join(re.sub(r"[^\w\s]", " ", (text or "").split(",")[0].lower()).split())
    return LOCATION_ALIASES.get(city, city)


def _connect():
    global _table_ready
    import psycopg
    from psycopg.rows import dict_row

    # prepare_threshold=None: Neon's pooler can't keep prepared statements between queries
    conn = psycopg.connect(DATABASE_URL, autocommit=True, prepare_threshold=None, connect_timeout=5, row_factory=dict_row)
    if not _table_ready:
        for statement in _SCHEMA:
            conn.execute(statement)
        _table_ready = True
    return conn


def save_run(role, location, stats, brief, telemetry):
    """Store a finished run. Returns True if saved."""
    if not DATABASE_URL:
        return False
    from psycopg.types.json import Jsonb

    salary = stats.get("salary") or {}
    top = [{"skill": s["skill"], "share": s["share"]} for s in (stats.get("tech_skills") or [])[:10]]
    try:
        with _connect() as conn:
            conn.execute(
                "INSERT INTO runs (role_norm, location_norm, postings, median_salary, currency, disclosed_share,"
                " outlook, top_skills, telemetry) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
                (normalise_role(role), normalise_location(location), stats.get("postings_analysed", 0),
                 salary.get("median"), salary.get("currency"), salary.get("disclosed_share"),
                 brief.get("hiring_outlook"), Jsonb(top), Jsonb(telemetry or {})),
            )
        return True
    except Exception as e:
        log.warning("Could not save run history: %s: %s", type(e).__name__, e)
        return False


def previous_run(role, location):
    """The most recent saved run for the same normalised role and location, or None."""
    if not DATABASE_URL:
        return None
    try:
        with _connect() as conn:
            return conn.execute(
                "SELECT created_at, postings, median_salary, currency FROM runs"
                " WHERE role_norm = %s AND location_norm = %s ORDER BY created_at DESC LIMIT 1",
                (normalise_role(role), normalise_location(location)),
            ).fetchone()
    except Exception as e:
        log.warning("Could not read run history: %s: %s", type(e).__name__, e)
        return None


def _delta_pct(now, before):
    return round((now - before) / before * 100, 1) if now is not None and before else None


def compute_trend(postings, median, currency, previous):
    """Change since `previous` ({created_at, postings, median_salary, currency}); None if there's no previous run.
    Pay is only compared when both runs report it in the same currency."""
    if not previous:
        return None
    same_currency = previous.get("currency") == currency
    created = previous.get("created_at")
    return {
        "previous_run_at": created.isoformat() if hasattr(created, "isoformat") else created,
        "previous_postings": previous.get("postings"),
        "postings_delta_pct": _delta_pct(postings, previous.get("postings")),
        "previous_median": previous.get("median_salary") if same_currency else None,
        "median_delta_pct": _delta_pct(median, previous.get("median_salary")) if same_currency else None,
    }


def trend_for(role, location, postings, median, currency):
    return compute_trend(postings, median, currency, previous_run(role, location))


def trend_note(trend):
    if not trend:
        return None
    parts = []
    if trend["postings_delta_pct"] is not None:
        parts.append(f"postings {trend['postings_delta_pct']:+.1f}% ({trend['previous_postings']} before)")
    if trend["median_delta_pct"] is not None:
        parts.append(f"median pay {trend['median_delta_pct']:+.1f}%")
    when = str(trend["previous_run_at"])[:10]
    return f"Trend vs the previous run on {when}: " + (", ".join(parts) or "no comparable figures") + "."


def recent_runs(limit=20):
    """Latest runs, newest first, for /api/history. Empty without a database."""
    if not DATABASE_URL:
        return []
    try:
        with _connect() as conn:
            rows = conn.execute(
                "SELECT id, created_at, role_norm, location_norm, postings, median_salary, currency,"
                " disclosed_share, outlook, top_skills, telemetry FROM runs ORDER BY created_at DESC LIMIT %s",
                (limit,),
            ).fetchall()
    except Exception as e:
        log.warning("Could not read run history: %s: %s", type(e).__name__, e)
        return []
    return [{**row, "created_at": row["created_at"].isoformat()} for row in rows]
