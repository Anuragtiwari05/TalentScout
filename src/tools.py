import hashlib
import json
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path

import requests
from langchain_core.tools import tool

from src.config import JOBSPIPE_API_KEY, get_required, has_key
from src.utils import extract_skills_keyword, neutralise_injection, record_api_call, submit_in_context

API_URL = "https://jsearch.p.rapidapi.com/search-v2"  # plain /search returns 404 on this API version
API_HOST = "jsearch.p.rapidapi.com"
JOBSPIPE_URL = "https://api.jobspipe.dev/v1/jobs/search"
# Vercel's filesystem is read-only except /tmp
CACHE_DIR = Path("/tmp/scout-cache") if os.getenv("VERCEL") else Path(__file__).resolve().parent.parent / ".cache"
RETRY_DELAYS = [1, 2, 4]
MAX_PAGES = 3
# Below this many JSearch postings we also ask JobsPipe (JSearch gives 10 per page)
MIN_FROM_PRIMARY = 20
# For evals and demos: make every search fail as if the jobs API were down
SIMULATE_API_ERROR = os.getenv("SCOUT_SIMULATE_API_ERROR") == "1"
# Words that usually sit next to a pay figure in a job description
# Where the requirements usually start; the first few hundred characters tend to be company boilerplate
REQUIREMENTS_HINT = re.compile(
    r"requirements|qualifications|skills|must have|what you.ll (?:need|bring|do)|you will|responsibilities|experience (?:with|in)",
    re.I,
)
# Sentences that tell us the level: years of experience, leading or mentoring people
EXPERIENCE_HINT = re.compile(r"\d+\s*\+?\s*(?:-|to)?\s*\d*\s*\+?\s*(?:years?|yrs?)|lead a team|manage a team|mentor|fresher|entry[- ]level", re.I)
PAY_HINT = re.compile(r"₹|\$|£|\brs\.?\s?\d|\binr\b|\blpa\b|\blakhs?\b|\blacs?\b|\bctc\b|per annum|per hour|/\s?hr\b", re.I)


def _cache_path(params):
    key = hashlib.md5(json.dumps(params, sort_keys=True).encode()).hexdigest()
    return CACHE_DIR / f"{key}.json"


def _cached_call(cache_key, send, name, has_results):
    """Run `send()` with retries, using the cache when possible. Returns (data, error), never raises."""
    path = _cache_path(cache_key)
    try:
        if path.exists():
            return json.loads(path.read_text(encoding="utf-8")), None
    except (OSError, ValueError):
        pass  # unreadable cache file: fetch again

    error = None
    for attempt in range(len(RETRY_DELAYS) + 1):
        try:
            record_api_call()
            resp = send()
        except requests.Timeout:
            error = f"{name} request timed out"
        except requests.RequestException as e:
            return None, f"{name} request failed: {e}"
        else:
            if resp.status_code == 200:
                try:
                    data = resp.json()
                except ValueError:
                    return None, f"{name} returned a response that isn't JSON"
                # Empty pages happen; don't cache those so a rerun can try again
                if has_results(data):
                    try:
                        CACHE_DIR.mkdir(parents=True, exist_ok=True)
                        path.write_text(json.dumps(data), encoding="utf-8")
                    except OSError:
                        pass  # a cache we can't write is only slower, not broken
                return data, None
            if resp.status_code == 429 or resp.status_code >= 500:
                error = f"{name} returned {resp.status_code}"
            else:
                # 400/401/403 and similar won't fix themselves, so don't retry
                return None, f"{name} returned {resp.status_code}: {resp.text[:200]}"

        if attempt < len(RETRY_DELAYS):
            time.sleep(RETRY_DELAYS[attempt])

    return None, f"{error} (gave up after {len(RETRY_DELAYS)} retries)"


# ---------- JSearch (primary) ----------

def _fetch_page(params, api_key):
    """Fetch one page from JSearch. Returns (data, error)."""
    headers = {"X-RapidAPI-Key": api_key, "X-RapidAPI-Host": API_HOST}
    return _cached_call(
        params,
        lambda: requests.get(API_URL, headers=headers, params=params, timeout=10),
        "JSearch",
        lambda data: bool(_results_and_cursor(data)[0]),
    )


def _results_and_cursor(data):
    """Results may be in data["data"] or data["data"]["jobs"]; the cursor in either place too."""
    inner = data.get("data")
    if isinstance(inner, dict):
        return inner.get("jobs") or [], inner.get("cursor") or data.get("cursor")
    return inner or [], data.get("cursor")


def _salary_text(job):
    """JSearch's salary string if it has one, else the parts of the description that mention pay."""
    text = job.get("job_salary_string") or job.get("job_salary")
    if text:
        return neutralise_injection(str(text))
    desc = neutralise_injection(job.get("job_description") or "")
    parts = [desc[max(0, m.start() - 60) : m.end() + 60] for m in PAY_HINT.finditer(desc)][:3]
    return " ... ".join(parts) or None


def skills_excerpt(description, size=800):
    """The part of a description most likely to list skills, for the LLM (keyword matching reads it all)."""
    description = description or ""
    m = REQUIREMENTS_HINT.search(description)
    start = max(0, m.start() - 40) if m else 0
    return description[start : start + size]


def experience_excerpt(description, size=300):
    """Snippets around years-of-experience or team-lead wording, so the LLM can judge seniority cheaply."""
    description = description or ""
    parts = [description[max(0, m.start() - 60) : m.end() + 40] for m in EXPERIENCE_HINT.finditer(description)][:3]
    return " ... ".join(" ".join(p.split()) for p in parts)[:size]


def _clean(job):
    # job_city/job_state are often empty; job_location is always filled
    location = ", ".join(x for x in (job.get("job_city"), job.get("job_state")) if x) or job.get("job_location")
    full_description = neutralise_injection(job.get("job_description") or "")
    return {
        "id": job.get("job_id"),
        "title": neutralise_injection(job.get("job_title")),
        "company": job.get("employer_name"),
        "location": location or None,
        "salary_min": job.get("job_min_salary"),
        "salary_max": job.get("job_max_salary"),
        "salary_currency": job.get("job_salary_currency"),  # JSearch rarely fills this; analyse falls back to the country's
        "salary_period": job.get("job_salary_period"),
        "salary_text": _salary_text(job),
        "salary_is_predicted": False,
        "created": job.get("job_posted_at_datetime_utc"),
        "contract_time": job.get("job_employment_type") or ", ".join(job.get("job_employment_types") or []) or None,
        "description": full_description[:600],
        "skills_text": skills_excerpt(full_description),
        "experience_text": experience_excerpt(full_description),
        # Keyword skills from the full description, merged with the LLM's skills in analyse
        "keyword_skills": extract_skills_keyword(f"{job.get('job_title') or ''} {full_description}"),
        "url": job.get("job_apply_link"),
        "source": "jsearch",
    }


def fetch_jsearch(title, location, country="in", max_days_old=30, pages=1):
    """Up to `pages` pages from JSearch. Returns {"postings", "error"}, never raises.
    Skipped (no postings, no error) when RAPIDAPI_KEY isn't set."""
    if not has_key("RAPIDAPI_KEY"):
        return {"postings": [], "error": None, "skipped": True}
    api_key = get_required("RAPIDAPI_KEY")

    params = {
        "query": f"{title} in {location}" if location else title,
        "country": country.lower(),
        "date_posted": "month" if max_days_old > 7 else "week",
        "num_pages": 1,
    }

    postings, seen, error = [], set(), None
    for _ in range(min(max(pages, 1), MAX_PAGES)):
        data, error = _fetch_page(params, api_key)
        if error:
            break
        results, cursor = _results_and_cursor(data)
        new = [_clean(job) for job in results if job.get("job_id") not in seen]
        if not new:
            break
        seen.update(p["id"] for p in new)
        postings.extend(new)
        if not cursor:
            break
        params = {**params, "cursor": cursor}

    return {"postings": postings, "error": error}


# ---------- JobsPipe (fallback) ----------

def _clean_jobspipe(job):
    full_description = neutralise_injection(job.get("description") or "")
    statuses = job.get("employment_statuses") or []
    return {
        "id": f"jobspipe-{job.get('id')}",
        "title": neutralise_injection(job.get("job_title")),
        "company": job.get("company"),
        "location": job.get("location"),
        # JobsPipe already annualises pay, in the posting's own currency
        "salary_min": job.get("min_annual_salary"),
        "salary_max": job.get("max_annual_salary"),
        "salary_currency": job.get("salary_currency"),
        "salary_period": "YEAR" if job.get("min_annual_salary") or job.get("max_annual_salary") else None,
        "salary_text": neutralise_injection(job.get("salary_string")),
        "salary_is_predicted": False,
        "created": job.get("date_posted"),
        "contract_time": ", ".join(statuses) or None,
        "description": full_description[:600],
        "skills_text": skills_excerpt(full_description),
        "experience_text": experience_excerpt(full_description),
        "keyword_skills": extract_skills_keyword(f"{job.get('job_title') or ''} {full_description}"),
        # JobsPipe has no apply_url: final_url is the off-site apply link when the board gives one
        "url": job.get("final_url") or job.get("url"),
        "source": "jobspipe",
    }


def fetch_jobspipe(title, location, country, max_days_old, limit=25):
    """One page of postings from JobsPipe. Returns {"postings", "error"}, never raises.

    Skipped (no postings, no error) when JOBSPIPE_API_KEY isn't set.
    """
    if not JOBSPIPE_API_KEY:
        return {"postings": [], "error": None, "skipped": True}

    body = {
        "job_title_or": [title],
        "posted_at_gte": (date.today() - timedelta(days=max_days_old)).isoformat(),
        "limit": limit,
    }
    if country:
        body["job_country_code_or"] = [country.upper()]
    if location:
        body["job_location_or"] = [location]

    headers = {"Authorization": f"Bearer {JOBSPIPE_API_KEY}", "Content-Type": "application/json"}
    data, error = _cached_call(
        {"source": "jobspipe", **body},
        lambda: requests.post(JOBSPIPE_URL, headers=headers, json=body, timeout=15),
        "JobsPipe",
        lambda d: bool(d.get("data")),
    )
    if error:
        return {"postings": [], "error": error}
    return {"postings": [_clean_jobspipe(job) for job in data.get("data") or []], "error": None}


@tool
def search_jobs(
    title: str, location: str, country: str = "in", max_days_old: int = 30, pages: int = 1, always_fallback: bool = False
) -> dict:
    """Search live job postings. Uses JSearch (Google for Jobs, which covers LinkedIn, Indeed, Glassdoor
    and more) first, and adds JobsPipe postings when JSearch fails or returns fewer than 20.

    Args:
        title: Job title to search for, e.g. "data engineer".
        location: City or region, e.g. "Bangalore".
        country: Two-letter country code, e.g. "in", "us", "gb".
        max_days_old: Only return recent postings.
        pages: Number of JSearch result pages to fetch (max 3).
        always_fallback: Also ask JobsPipe however many JSearch returns (set by the agent on retries).

    Returns a dict with "postings" (list of postings), "total" (number of postings returned),
    "sources_used" (postings per source) and "error" (a message, or None if all went well).
    """
    if SIMULATE_API_ERROR:
        return {"postings": [], "total": 0, "sources_used": {}, "error": "Simulated jobs API error (SCOUT_SIMULATE_API_ERROR=1)"}
    backup = None
    if not has_key("RAPIDAPI_KEY"):
        # No JSearch key: JobsPipe is the only source
        only = fetch_jobspipe(title, location, country, max_days_old)
        if only.get("skipped"):
            return {"postings": [], "total": 0, "sources_used": {}, "error": "No job source is set up (RAPIDAPI_KEY or JOBSPIPE_API_KEY)."}
        return {"postings": only["postings"], "total": len(only["postings"]), "sources_used": {"jobspipe": len(only["postings"])},
                "error": only["error"]}
    if always_fallback:
        # Both sources are wanted anyway, so ask them at the same time
        with ThreadPoolExecutor(max_workers=2) as pool:
            primary_job = submit_in_context(pool, fetch_jsearch, title, location, country, max_days_old, pages)
            backup_job = submit_in_context(pool, fetch_jobspipe, title, location, country, max_days_old)
            primary, backup = primary_job.result(), backup_job.result()
    else:
        primary = fetch_jsearch(title, location, country, max_days_old, pages)
    postings, errors = list(primary["postings"]), [primary["error"]] if primary["error"] else []
    sources = {"jsearch": len(postings)}

    if backup is None and (primary["error"] or len(postings) < MIN_FROM_PRIMARY):
        backup = fetch_jobspipe(title, location, country, max_days_old)
    if backup and not backup.get("skipped"):
        postings.extend(backup["postings"])
        sources["jobspipe"] = len(backup["postings"])
        if backup["error"]:
            errors.append(backup["error"])

    return {
        "postings": postings,
        "total": len(postings),
        "sources_used": sources,
        "error": "; ".join(errors) or None,
    }


_COMPANY_SUFFIX = re.compile(r"\b(private limited|pvt ltd|pvt|inc|ltd|limited)\b")


def _norm(text):
    """Lowercase, punctuation to spaces, company suffixes dropped, spaces collapsed."""
    text = re.sub(r"[^\w\s]", " ", (text or "").lower())
    return " ".join(_COMPANY_SUFFIX.sub(" ", text).split())


def dedupe_key(p):
    # Sources write the location differently ("Mumbai, Maharashtra" vs "Mumbai, Maharashtra, India"),
    # so only the first part (usually the city) is compared
    city = (p.get("location") or "").split(",")[0]
    return _norm(p.get("title")), _norm(p.get("company")), _norm(city)


def dedupe(postings):
    """Drop duplicates by id, then by normalised (title, company, city), across sources."""
    seen_ids, seen_keys, unique = set(), set(), []
    for p in postings:
        key = dedupe_key(p)
        if p.get("id") in seen_ids or key in seen_keys:
            continue
        seen_ids.add(p.get("id"))
        seen_keys.add(key)
        unique.append(p)
    return unique
