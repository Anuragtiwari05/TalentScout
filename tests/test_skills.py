from src.tools import dedupe, dedupe_key
from src.utils import (
    count_skills,
    extract_skills_keyword,
    normalise_seniority,
    normalise_skill,
    seniority_from_text,
    skill_table,
    split_skills,
)


def test_dedupe_normalises_title_company_and_city():
    a = {"id": "1", "title": "Data Analyst", "company": "Acme Pvt Ltd", "location": "Mumbai, Maharashtra"}
    b = {"id": "2", "title": "data analyst!", "company": "ACME", "location": "Mumbai, Maharashtra, India"}
    c = {"id": "1", "title": "Something else", "company": "Other", "location": "Pune"}  # same id as a
    d = {"id": "3", "title": "Data Analyst", "company": "Acme", "location": "Pune"}
    assert dedupe_key(a) == dedupe_key(b)
    assert [p["id"] for p in dedupe([a, b, c, d])] == ["1", "3"]


def test_skill_aliases():
    assert normalise_skill(" ReactJS. ") == "react"
    assert normalise_skill("Postgres") == "postgresql"
    assert normalise_skill("MS Excel") == "excel"
    assert normalise_skill("Communication Skills") == "communication"
    assert normalise_skill("problem-solving") == "problem solving"


def test_skills_counted_once_per_posting():
    counts = dict(count_skills([["Python", "python3", "py"], ["Node", "nodejs"], ["python"]]))
    assert counts == {"python": 2, "node.js": 1}
    assert skill_table([{"sql"}, {"sql", "python"}], 2)[0] == {"skill": "sql", "postings": 2, "share": 1.0}


def test_keyword_extraction_whole_words():
    skills = extract_skills_keyword("Need SQL, Power BI and Excel. Excel in a fast team. Javascript not Java-ish? java.")
    assert {"sql", "power bi", "excel", "javascript", "java"} <= set(skills)
    assert "excel" not in extract_skills_keyword("You will excel in this role")


def test_soft_tech_split():
    tech, soft = split_skills(["SQL", "Communication skills", "Python", "team player"], ["stakeholder management"])
    assert tech == {"sql", "python"}
    assert soft == {"communication", "teamwork", "stakeholder management"}
    # the model's soft list stays soft even for a skill we don't know
    assert split_skills([], ["storytelling"]) == (set(), {"storytelling"})


def test_seniority_rules():
    assert seniority_from_text("Data Analyst Intern") == "intern"
    assert seniority_from_text("Sr. Data Analyst") == "senior"
    assert seniority_from_text("Lead Data Analyst") == "lead"
    assert seniority_from_text("Data Analyst", "Requires 2-4 years of experience") == "mid"
    assert seniority_from_text("Data Analyst", "6+ years in analytics") == "senior"
    assert seniority_from_text("Data Analyst", "0-1 yrs, freshers welcome") == "junior"
    assert seniority_from_text("Data Analyst", "You will lead a team of analysts") == "lead"
    assert seniority_from_text("Data Analyst", "Great culture") == "unknown"
    assert normalise_seniority("Mid-Level") == "mid" and normalise_seniority("Sr.") == "senior"
    assert normalise_seniority("whatever") == "unknown"
