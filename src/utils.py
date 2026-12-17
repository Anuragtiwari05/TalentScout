import functools
import re
import statistics
from collections import Counter
from datetime import datetime, timezone

from langgraph.errors import GraphInterrupt

COUNTRY_CURRENCY = {"in": "INR", "us": "USD", "gb": "GBP"}
# Fixed rates, good enough for a market brief; update now and then
FX_TO_INR = {"INR": 1, "USD": 83, "GBP": 105, "EUR": 90}

PERIOD_TO_YEAR = {"HOUR": 2080, "DAY": 260, "WEEK": 52, "MONTH": 12, "YEAR": 1}
# Yearly pay outside this range (in INR) is almost surely a misread or a typo
SANE_YEARLY_INR = (50_000, 20_000_000)


def _yearly(low, high, period):
    """Midpoint of a pay range scaled to a year, or None if there are no numbers."""
    values = [v for v in (low, high) if v]
    if not values:
        return None
    mid = sum(values) / len(values)
    period = (period or "").upper()
    if period in PERIOD_TO_YEAR:
        mid *= PERIOD_TO_YEAR[period]
    elif mid < 200:  # no period given and it looks like an hourly rate
        mid *= 2080
    return float(mid)


def annual_salary(p, default_currency="INR"):
    """Yearly pay for a posting as {"amount", "currency", "source"}, or None if it isn't disclosed.

    Structured min/max + period first, then pay parsed from the salary text or description.
    Unknown currencies and implausible amounts count as not disclosed.
    """
    if p.get("salary_is_predicted"):
        return None
    amount = _yearly(p.get("salary_min"), p.get("salary_max"), p.get("salary_period"))
    currency, source = p.get("salary_currency") or default_currency, "structured"
    if amount is None:
        pay = parse_salary_text(p.get("salary_text")) or parse_salary_text(p.get("description"))
        if not pay:
            return None
        amount, currency, source = _yearly(pay["min"], pay["max"], pay["period"]), pay["currency"], "text"

    currency = currency.upper()
    if currency not in FX_TO_INR:
        return None
    low, high = SANE_YEARLY_INR
    if not low <= amount * FX_TO_INR[currency] <= high:
        return None
    return {"amount": amount, "currency": currency, "source": source}


def salary_stats(postings, from_cur, to_cur):
    """Annual pay percentiles in `to_cur`. `from_cur` is assumed for postings that don't name a currency."""
    salaries, conversions, from_text = [], {}, 0
    for p in postings:
        pay = annual_salary(p, from_cur)
        if not pay:
            continue
        if pay["currency"] != to_cur:
            conversions[pay["currency"]] = conversions.get(pay["currency"], 0) + 1
        from_text += pay["source"] == "text"
        salaries.append(pay["amount"] * FX_TO_INR[pay["currency"]] / FX_TO_INR[to_cur])

    stats = {
        "median": None,
        "p25": None,
        "p75": None,
        "disclosed_share": round(len(salaries) / len(postings), 2) if postings else 0.0,
        "n_with_pay": len(salaries),
        "n_parsed_from_text": from_text,
        "currency": to_cur,
        "period": "annual",
        "conversions": conversions,  # {currency: postings converted to to_cur}
    }
    if len(salaries) >= 3:
        p25, median, p75 = statistics.quantiles(salaries, n=4)
        stats.update(median=round(median), p25=round(p25), p75=round(p75))
    else:
        stats["reason"] = "fewer than 3 postings disclose pay"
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
        "with_date": len(ages),
        "posted_last_7d": sum(1 for a in ages if a <= 7),
        "posted_last_30d": sum(1 for a in ages if a <= 30),
        "top_employers": employers.most_common(5),
    }


SKILL_ALIASES = {
    # databases
    "postgres": "postgresql", "postgre": "postgresql", "postgre sql": "postgresql",
    "my sql": "mysql", "mongo": "mongodb", "mongo db": "mongodb",
    "ms sql": "sql server", "mssql": "sql server", "microsoft sql server": "sql server",
    # languages
    "js": "javascript", "es6": "javascript", "ts": "typescript",
    "golang": "go", "py": "python", "python3": "python",
    "c sharp": "c#", "cpp": "c++", "c plus plus": "c++", "dotnet": ".net", "dot net": ".net",
    "html5": "html", "css3": "css",
    # frameworks
    "react.js": "react", "reactjs": "react", "react js": "react",
    "node": "node.js", "nodejs": "node.js", "node js": "node.js",
    "next": "next.js", "nextjs": "next.js", "next js": "next.js",
    "vue.js": "vue", "vuejs": "vue", "angularjs": "angular", "angular.js": "angular",
    "express.js": "express", "expressjs": "express", "springboot": "spring boot",
    "sklearn": "scikit-learn", "scikit learn": "scikit-learn",
    # cloud and devops
    "amazon web services": "aws", "aws cloud": "aws",
    "google cloud": "gcp", "google cloud platform": "gcp", "microsoft azure": "azure",
    "k8s": "kubernetes", "ci cd": "ci/cd", "cicd": "ci/cd", "ci/cd pipelines": "ci/cd",
    # apis
    "rest api": "rest apis", "restful api": "rest apis", "restful apis": "rest apis", "rest": "rest apis",
    # data and ai
    "ms excel": "excel", "microsoft excel": "excel", "advanced excel": "excel",
    "powerbi": "power bi", "microsoft power bi": "power bi",
    "ml": "machine learning", "ai": "artificial intelligence", "dl": "deep learning",
    "nlp": "natural language processing", "gen ai": "generative ai", "genai": "generative ai",
    "llms": "llm", "large language models": "llm",
}


def normalise_skill(s):
    s = " ".join(s.lower().strip(" .,;:-").split())
    return SKILL_ALIASES.get(s, s)


def count_skills(skill_lists):
    """Count how many postings mention each skill (once per posting, after merging variants)."""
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


def outlook_hint(demand, salary, n, skills=None):
    """Rule-of-thumb hiring outlook: the LLM's suggestion, and the fallback when it gives none.

    Under 15 postings means a niche role or thin data. Over half of 30+ postings
    from the last week means a fast-moving market where employers compete for people.
    Few employers disclosing pay (under 20%, on 50+ postings) usually means pay is negotiated hard.
    """
    demand, salary = demand or {}, salary or {}
    recent = demand.get("posted_last_7d", 0)
    if n < 15:
        label, reason = "Hard to fill", f"Only {n} postings found, so the role is niche or the data is thin."
    elif n >= 30 and recent / n > 0.5:
        label, reason = "Competitive", f"{recent} of {n} postings are from the last 7 days, so the market is moving fast."
    elif n >= 50 and salary.get("disclosed_share", 0) < 0.2:
        label, reason = "Competitive", "Under 20% of postings disclose pay, which suggests pay is negotiated case by case."
    else:
        label, reason = "Favourable", "Steady demand with no strong signs of a tight market."

    missing = [
        name for name, ok in (
            ("salary", salary.get("median") is not None),
            ("skills", bool(skills)),
            ("posting date", bool(demand.get("with_date"))),
        ) if not ok
    ]
    if n and missing:
        reason += f" No {' or '.join(missing)} data was available, so this rests on less evidence."
    return label, reason


def safe_node(fn):
    """Turn a node crash into an entry in `errors` so the run keeps going."""
    @functools.wraps(fn)
    def wrapper(state):
        try:
            return fn(state)
        except GraphInterrupt:
            raise  # interrupt() works by raising, let LangGraph handle it
        except Exception as e:
            return {"errors": [f"{fn.__name__}: {e}"]}
    return wrapper


# Common skills for the keyword fallback; variants are mapped by normalise_skill
SKILL_KEYWORDS = [
    "python", "java", "javascript", "typescript", "c++", "c#", ".net", "golang", "rust", "kotlin", "swift",
    "php", "ruby", "scala", "sql", "mysql", "postgresql", "postgres", "mongodb", "redis", "oracle",
    "nosql", "html", "css", "react", "react.js", "angular", "vue", "next.js", "node.js", "nodejs",
    "express", "django", "flask", "fastapi", "spring boot", "graphql", "rest api", "rest apis",
    "microservices", "aws", "azure", "gcp", "docker", "kubernetes", "terraform", "jenkins", "ci/cd",
    "git", "linux", "kafka", "spark", "hadoop", "airflow", "snowflake", "databricks", "etl",
    "machine learning", "deep learning", "nlp", "tensorflow", "pytorch", "pandas", "numpy",
    "generative ai", "llm", "excel", "power bi", "tableau", "looker", "statistics", "data analysis",
    "data visualization", "salesforce", "sap", "jira", "agile", "scrum", "figma", "selenium",
    "communication", "stakeholder management", "project management", "product management",
]
_SKILL_PATTERNS = [
    (s, re.compile(r"(?<![\w.+#])" + re.escape(s) + r"(?![\w+#])" + (r"(?!\s+(?:in|at)\b)" if s == "excel" else ""), re.I))
    for s in SKILL_KEYWORDS
]


def extract_skills_keyword(text):
    """Skills from SKILL_KEYWORDS that appear in the text as whole words."""
    text = text or ""
    return sorted({normalise_skill(s) for s, pattern in _SKILL_PATTERNS if pattern.search(text)})


_RANGE = r"\s*(?:-|–|to)\s*"
_LAKH = re.compile(r"(\d+(?:\.\d+)?)(?:" + _RANGE + r"(\d+(?:\.\d+)?))?\s*(?:lpa|lakhs?|lacs?|l\.?p\.?a)\b", re.I)
_RUPEE = re.compile(
    r"(?:₹|\brs\.?|\binr)\s*([\d,]{3,}(?:\.\d+)?)(?:" + _RANGE + r"(?:₹|rs\.?|inr)?\s*([\d,]{3,}(?:\.\d+)?))?", re.I
)
_DOLLAR = re.compile(
    r"\$\s*([\d,]+(?:\.\d+)?)\s*(k)?(?:" + _RANGE + r"\$?\s*([\d,]+(?:\.\d+)?)\s*(k)?)?"
    r"\s*(?:/|per|an|a)?\s*(hr|hour|hourly|yr|year|annum|month|mo)?\b", re.I
)
_PERIODS = {"hr": "HOUR", "hour": "HOUR", "hourly": "HOUR", "month": "MONTH", "mo": "MONTH",
            "yr": "YEAR", "year": "YEAR", "annum": "YEAR"}
# Yearly pay outside these bounds is almost certainly a misread (a phone number, a funding round...)
_PLAUSIBLE_YEARLY = {"INR": (100_000, 20_000_000), "USD": (10_000, 1_000_000)}


def _num(s, thousands=False):
    value = float(s.replace(",", ""))
    return value * 1000 if thousands else value


def _period_after(text, end, default="YEAR"):
    tail = text[end : end + 25].lower()
    if re.search(r"per hour|/\s?hr|/\s?hour|hourly", tail):
        return "HOUR"
    if re.search(r"per month|/\s?month|monthly|p\.?m\.?\b", tail):
        return "MONTH"
    return default


def _from_lakh(m, text):
    lo, hi = float(m.group(1)) * 100_000, float(m.group(2) or m.group(1)) * 100_000
    return {"min": lo, "max": hi, "period": "YEAR", "currency": "INR"}


def _from_rupee(m, text):
    lo, hi = _num(m.group(1)), _num(m.group(2) or m.group(1))
    return {"min": lo, "max": hi, "period": _period_after(text, m.end()), "currency": "INR"}


def _from_dollar(m, text):
    lo = _num(m.group(1), bool(m.group(2)))
    hi = _num(m.group(3), bool(m.group(4) or m.group(2))) if m.group(3) else lo
    period = _PERIODS.get((m.group(5) or "").lower()) or ("HOUR" if lo < 200 else "YEAR")
    return {"min": lo, "max": hi, "period": period, "currency": "USD"}


def parse_salary_text(text):
    """Pull a pay range out of free text. Handles "6-10 LPA", "8 lakh", "₹6,00,000 - ₹10,00,000",
    "$80,000 - $100,000", "$80k" and "$45/hr". Returns {min, max, period, currency} or None."""
    if not text:
        return None
    # Use whichever pay mention comes first in the text
    matches = [(m, build) for pattern, build in ((_LAKH, _from_lakh), (_RUPEE, _from_rupee), (_DOLLAR, _from_dollar))
               for m in [pattern.search(text)] if m]
    for m, build in sorted(matches, key=lambda pair: pair[0].start()):
        pay = build(m, text)
        yearly = _yearly(pay["min"], pay["max"], pay["period"])
        low, high = _PLAUSIBLE_YEARLY[pay["currency"]]
        if yearly and low <= yearly <= high:
            return pay
    return None
