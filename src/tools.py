import hashlib
import json
import time
from pathlib import Path

import requests
from langchain_core.tools import tool

from src.config import get_required

API_URL = "https://jsearch.p.rapidapi.com/search-v2"  # plain /search returns 404 on this API version
API_HOST = "jsearch.p.rapidapi.com"
CACHE_DIR = Path(__file__).resolve().parent.parent / ".cache"
RETRY_DELAYS = [1, 2, 4]
MAX_PAGES = 3


def _cache_path(params):
    key = hashlib.md5(json.dumps(params, sort_keys=True).encode()).hexdigest()
    return CACHE_DIR / f"{key}.json"


def _fetch_page(params, api_key):
    """Fetch one page from JSearch, using the cache when possible. Returns (data, error)."""
    path = _cache_path(params)
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8")), None

    headers = {"X-RapidAPI-Key": api_key, "X-RapidAPI-Host": API_HOST}
    error = None
    for attempt in range(len(RETRY_DELAYS) + 1):
        try:
            resp = requests.get(API_URL, headers=headers, params=params, timeout=10)
        except requests.Timeout:
            error = "JSearch request timed out"
        except requests.RequestException as e:
            return None, f"JSearch request failed: {e}"
        else:
            if resp.status_code == 200:
                data = resp.json()
                # JSearch sometimes returns an empty page; don't cache those so a rerun can try again
                if _results_and_cursor(data)[0]:
                    CACHE_DIR.mkdir(exist_ok=True)
                    path.write_text(json.dumps(data), encoding="utf-8")
                return data, None
            if resp.status_code == 429 or resp.status_code >= 500:
                error = f"JSearch returned {resp.status_code}"
            else:
                # 400/401/403 and similar won't fix themselves, so don't retry
                return None, f"JSearch returned {resp.status_code}: {resp.text[:200]}"

        if attempt < len(RETRY_DELAYS):
            time.sleep(RETRY_DELAYS[attempt])

    return None, f"{error} (gave up after {len(RETRY_DELAYS)} retries)"


def _results_and_cursor(data):
    """Results may be in data["data"] or data["data"]["jobs"]; the cursor in either place too."""
    inner = data.get("data")
    if isinstance(inner, dict):
        return inner.get("jobs") or [], inner.get("cursor") or data.get("cursor")
    return inner or [], data.get("cursor")


def _clean(job):
    location = ", ".join(x for x in (job.get("job_city"), job.get("job_state")) if x)
    return {
        "id": job.get("job_id"),
        "title": job.get("job_title"),
        "company": job.get("employer_name"),
        "location": location or None,
        "salary_min": job.get("job_min_salary"),
        "salary_max": job.get("job_max_salary"),
        "salary_period": job.get("job_salary_period"),
        "salary_is_predicted": False,
        "created": job.get("job_posted_at_datetime_utc"),
        "contract_time": job.get("job_employment_type"),
        "description": (job.get("job_description") or "")[:600],
        "url": job.get("job_apply_link"),
    }


@tool
def search_jobs(title: str, location: str, country: str = "in", max_days_old: int = 30, pages: int = 1) -> dict:
    """Search live job postings on JSearch (Google for Jobs, which covers LinkedIn, Indeed, Glassdoor and more).

    Args:
        title: Job title to search for, e.g. "data engineer".
        location: City or region, e.g. "Bangalore".
        country: Two-letter country code, e.g. "in", "us", "gb".
        max_days_old: Only return recent postings (up to a week if 7 or less, else up to a month).
        pages: Number of result pages to fetch (max 3).

    Returns a dict with "postings" (list of postings), "total" (number of postings
    returned) and "error" (a message, or None if all went well).
    """
    try:
        api_key = get_required("RAPIDAPI_KEY")
    except RuntimeError as e:
        return {"postings": [], "total": 0, "error": str(e)}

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

    return {"postings": postings, "total": len(postings), "error": error}


def dedupe(postings):
    """Drop duplicates by id, then by (title, company, location) ignoring case."""
    seen_ids, seen_keys, unique = set(), set(), []
    for p in postings:
        key = tuple((p.get(f) or "").lower() for f in ("title", "company", "location"))
        if p.get("id") in seen_ids or key in seen_keys:
            continue
        seen_ids.add(p.get("id"))
        seen_keys.add(key)
        unique.append(p)
    return unique
