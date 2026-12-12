import statistics
from collections import Counter
from datetime import datetime, timezone

COUNTRY_CURRENCY = {"in": "INR", "us": "USD", "gb": "GBP"}
FX_TO_INR = {"INR": 1, "USD": 83, "GBP": 105}


def annual_salary(p):
    """Yearly pay for a posting, or None if it isn't disclosed."""
    if p.get("salary_is_predicted"):
        return None
    values = [v for v in (p.get("salary_min"), p.get("salary_max")) if v]
    if not values:
        return None
    mid = sum(values) / len(values)
    if mid < 200:  # looks like an hourly rate
        mid *= 2080
    return float(mid)


def salary_stats(postings, from_cur, to_cur):
    rate = FX_TO_INR.get(from_cur, 1) / FX_TO_INR.get(to_cur, 1)
    salaries = [s * rate for s in map(annual_salary, postings) if s is not None]

    stats = {
        "median": None,
        "p25": None,
        "p75": None,
        "disclosed_share": round(len(salaries) / len(postings), 2) if postings else 0.0,
        "n_with_pay": len(salaries),
        "currency": to_cur,
    }
    if len(salaries) >= 3:
        p25, median, p75 = statistics.quantiles(salaries, n=4)
        stats.update(median=round(median), p25=round(p25), p75=round(p75))
    return stats


def _days_ago(created):
    try:
        posted = datetime.fromisoformat(created.replace("Z", "+00:00"))
    except (AttributeError, ValueError):
        return None
    if posted.tzinfo is None:
        posted = posted.replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc) - posted).days


def demand_stats(postings):
    ages = [a for a in (_days_ago(p.get("created")) for p in postings) if a is not None]
    employers = Counter(p["company"] for p in postings if p.get("company"))
    return {
        "count": len(postings),
        "posted_last_7d": sum(1 for a in ages if a <= 7),
        "posted_last_30d": sum(1 for a in ages if a <= 30),
        "top_employers": employers.most_common(5),
    }


SKILL_ALIASES = {
    "postgres": "postgresql",
    "js": "javascript",
    "ts": "typescript",
    "node": "node.js",
    "nodejs": "node.js",
    "react.js": "react",
    "reactjs": "react",
    "vue.js": "vue",
    "vuejs": "vue",
    "ms excel": "excel",
    "microsoft excel": "excel",
    "advanced excel": "excel",
    "powerbi": "power bi",
    "microsoft power bi": "power bi",
    "ml": "machine learning",
    "ai": "artificial intelligence",
    "dl": "deep learning",
    "nlp": "natural language processing",
    "k8s": "kubernetes",
    "amazon web services": "aws",
    "google cloud": "gcp",
    "google cloud platform": "gcp",
    "microsoft azure": "azure",
    "golang": "go",
    "py": "python",
    "python3": "python",
    "c sharp": "c#",
    "mongo": "mongodb",
    "ci cd": "ci/cd",
    "cicd": "ci/cd",
    "rest api": "rest apis",
    "restful apis": "rest apis",
    "gen ai": "generative ai",
    "genai": "generative ai",
}


def normalise_skill(s):
    s = s.lower().strip()
    return SKILL_ALIASES.get(s, s)


def count_skills(skill_lists):
    """Count how many postings mention each skill (once per posting)."""
    counts = Counter()
    for skills in skill_lists:
        counts.update({normalise_skill(s) for s in skills if s and s.strip()})
    return counts.most_common(15)


def confidence_for(n):
    if n >= 30:
        return "High"
    if n >= 10:
        return "Medium"
    return "Low"
