import hashlib
import json
import time
from pathlib import Path

import requests
from langchain_core.tools import tool

from src.config import get_required

API_URL = "https://api.adzuna.com/v1/api/jobs/{country}/search/{page}"
CACHE_DIR = Path(__file__).resolve().parent.parent / ".cache"
RETRY_DELAYS = [1, 2, 4]


def _cache_path(params):
    # app_key is left out so the cache key doesn't depend on credentials
    key_data = {k: v for k, v in params.items() if k not in ("app_id", "app_key")}
    key = hashlib.md5(json.dumps(key_data, sort_keys=True).encode()).hexdigest()
    return CACHE_DIR / f"{key}.json"


def _fetch_page(country, page, params):
    """Fetch one page from Adzuna, using the cache when possible. Returns (data, error)."""
    path = _cache_path({**params, "country": country, "page": page})
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8")), None

    url = API_URL.format(country=country, page=page)
    error = None
    for attempt in range(len(RETRY_DELAYS) + 1):
        try:
            resp = requests.get(url, params=params, timeout=10)
        except requests.Timeout:
            error = "Adzuna request timed out"
        except requests.RequestException as e:
            return None, f"Adzuna request failed: {e}"
        else:
            if resp.status_code == 200:
                data = resp.json()
                CACHE_DIR.mkdir(exist_ok=True)
                path.write_text(json.dumps(data), encoding="utf-8")
                return data, None
            if resp.status_code == 429 or resp.status_code >= 500:
                error = f"Adzuna returned {resp.status_code}"
            else:
                # 400/401 and similar won't fix themselves, so don't retry
                return None, f"Adzuna returned {resp.status_code}: {resp.text[:200]}"

        if attempt < len(RETRY_DELAYS):
            time.sleep(RETRY_DELAYS[attempt])

    return None, f"{error} (gave up after {len(RETRY_DELAYS)} retries)"


def _clean(job):
    return {
        "id": str(job.get("id", "")),
        "title": job.get("title", ""),
        "company": (job.get("company") or {}).get("display_name", ""),
        "location": (job.get("location") or {}).get("display_name", ""),
        "salary_min": job.get("salary_min"),
        "salary_max": job.get("salary_max"),
        "salary_is_predicted": str(job.get("salary_is_predicted", "0")) == "1",
        "created": job.get("created", ""),
        "contract_time": job.get("contract_time"),
        "description": (job.get("description") or "")[:600],
        "url": job.get("redirect_url", ""),
    }


@tool
def search_jobs(title: str, location: str, country: str = "in", max_days_old: int = 30, pages: int = 1) -> dict:
    """Search live job postings on Adzuna.

    Args:
        title: Job title to search for, e.g. "data engineer".
        location: City or region, e.g. "Bangalore".
        country: Two-letter Adzuna country code, e.g. "in", "us", "gb".
        max_days_old: Only return postings from the last N days.
        pages: Number of result pages to fetch (50 postings each, max 2).

    Returns a dict with "postings" (list of postings), "total" (total matches
    reported by Adzuna) and "error" (a message, or None if all went well).
    """
    try:
        app_id = get_required("ADZUNA_APP_ID")
        app_key = get_required("ADZUNA_APP_KEY")
    except RuntimeError as e:
        return {"postings": [], "total": 0, "error": str(e)}

    params = {
        "app_id": app_id,
        "app_key": app_key,
        "what": title,
        "where": location,
        "results_per_page": 50,
        "max_days_old": max_days_old,
        "content-type": "application/json",
    }

    postings, total, error = [], 0, None
    for page in range(1, min(max(pages, 1), 2) + 1):
        data, error = _fetch_page(country.lower(), page, params)
        if error:
            break
        total = data.get("count", total)
        results = data.get("results", [])
        postings.extend(_clean(job) for job in results)
        if len(results) < 50:
            break  # no more pages

    return {"postings": postings, "total": total, "error": error}


def dedupe(postings):
    """Drop duplicates by id, then by (title, company, location) ignoring case."""
    seen_ids, seen_keys, unique = set(), set(), []
    for p in postings:
        key = (p.get("title", "").lower(), p.get("company", "").lower(), p.get("location", "").lower())
        if p.get("id") in seen_ids or key in seen_keys:
            continue
        seen_ids.add(p.get("id"))
        seen_keys.add(key)
        unique.append(p)
    return unique
