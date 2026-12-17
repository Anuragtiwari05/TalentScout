from src.nodes import check_brief, fix_with_templates, templates
from src.utils import find_numbers, grounding_values, outlook_hint, unverified_numbers

STATS = {
    "role": "Data Analyst",
    "location": "Bangalore",
    "postings_analysed": 58,
    "postings_with_skills": 55,
    "demand": {"count": 58, "with_date": 58, "posted_last_7d": 31, "posted_last_30d": 58,
               "top_employers": [["Acme", 4]]},
    "salary": {"median": 1_234_567, "p25": 912_000, "p75": 1_500_000, "n_with_pay": 12,
               "disclosed_share": 0.21, "currency": "INR"},
    "tech_skills": [{"skill": "sql", "postings": 42, "share": 0.72}, {"skill": "python", "postings": 30, "share": 0.52}],
    "trend": {"postings_delta_pct": 18.4, "median_delta_pct": -3.0},
}
GROUND = grounding_values(STATS, ["Removed 5 duplicates"])


def bad(text):
    return unverified_numbers(text, GROUND)


def test_find_numbers_units_and_ranges():
    values = {n["raw"]: n["value"] for n in find_numbers("₹12.3 lakh, 12-15 LPA, $85k, 1.2 million, 2 crore, 40%")}
    assert values["12.3 lakh"] == 1_230_000 and values["12"] == 1_200_000 and values["15 LPA"] == 1_500_000
    assert values["85k"] == 85_000 and values["1.2 million"] == 1_200_000 and values["2 crore"] == 20_000_000
    assert values["40%"] == 40
    assert find_numbers("Python3, p25, S3, in 2025") == []


def test_grounded_numbers_pass():
    assert bad("31 of 58 postings are from the last 7 days.") == []
    assert bad("Median pay is ₹12.3 lakh (₹9.1-15 lakh middle half).") == []
    assert bad("Median pay is 1,234,567 INR; roughly 12 lakh.") == []
    assert bad("SQL is in 72% of postings, about 42 of them.") == []
    assert bad("21% disclose pay; postings rose 18.4% and pay fell 3%.") == []
    assert bad("53% of postings are recent.") == []  # 31/58, a count over a main total
    assert bad("5 duplicates were removed.") == []  # from the run notes the model saw


def test_ungrounded_numbers_fail():
    assert bad("Median pay is ₹20 lakh.") == ["20 lakh"]
    assert bad("SQL is in 99% of postings.") == ["99%"]
    assert bad("There are 140 postings.") == ["140"]


def make_brief(**changes):
    brief = {
        "summary": "58 postings found. Pay is around ₹25 lakh.",
        "outlook_reason": "31 of 58 postings are recent.",
        "insights": [
            {"dimension": "compensation", "text": "Median pay is ₹30 lakh. It varies.", "confidence": "Low", "postings_count": 12},
            {"dimension": "skills", "text": "SQL leads with 42 postings.", "confidence": "High", "postings_count": 42},
        ],
        "recommendations": {"job_title": "Data Analyst", "lead_skills": ["sql", "python"],
                            "salary_band": {"min": 2_000_000, "max": 3_000_000, "currency": "INR"}},
    }
    brief.update(changes)
    return brief


def test_check_brief_finds_bad_numbers_and_band():
    checked, unverified = check_brief(make_brief(), GROUND)
    assert checked == 8
    assert unverified == ["25 lakh", "30 lakh", "2,000,000", "3,000,000"]


def test_fix_with_templates_makes_brief_fully_grounded():
    brief = make_brief()
    hint = outlook_hint(STATS["demand"], STATS["salary"], 58, STATS["tech_skills"])
    replaced = fix_with_templates(brief, GROUND, templates(STATS, hint), "Data Analyst", ["sql"], STATS["salary"])
    assert replaced == 3
    assert brief["summary"].startswith("58 postings found. Based on 58 postings")
    assert brief["insights"][0]["text"].startswith("Median disclosed pay is 1,234,567 INR") and "It varies." in brief["insights"][0]["text"]
    assert brief["recommendations"]["salary_band"]["min"] == 912_000
    assert check_brief(brief, GROUND)[1] == []


def test_templates_are_grounded():
    hint = outlook_hint(STATS["demand"], STATS["salary"], 58, STATS["tech_skills"])
    stats = {**STATS, "outlook_hint": {"label": hint[0], "reason": hint[1]}}
    ground = grounding_values(stats)
    for text in templates(STATS, hint).values():
        assert unverified_numbers(text, ground) == [], text
