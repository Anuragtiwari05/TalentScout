"""Job description from a finished brief. The model writes the summary and responsibilities (from phrases
common in the postings); title, skills, salary and location are filled in by code from the stats, so they
can't drift. Any sentence or bullet with a number not found in the stats is dropped."""
import re
from collections import Counter

from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel, Field

from src.llm import get_llm, structured
from src.schemas import SalaryBand
from src.utils import DATA_RULE, as_data, find_numbers, grounding_values, is_grounded, split_sentences, unverified_numbers

MUST_HAVE_SHARE = 0.25  # tech skills in at least a quarter of postings are must-haves
ACTION_VERBS = {
    "analyse", "analyze", "build", "design", "develop", "create", "maintain", "work", "collaborate", "partner",
    "own", "drive", "manage", "support", "deliver", "write", "perform", "conduct", "prepare", "identify",
    "translate", "present", "monitor", "automate", "ensure", "lead", "implement", "optimise", "optimize",
    "extract", "clean", "communicate", "define", "track", "report", "gather", "interpret", "test", "deploy",
}


class JDDraft(BaseModel):
    """The part of the JD the model writes."""
    summary: str = Field(description="Two or three sentences on the role and why it matters")
    responsibilities: list[str] = Field(min_length=3, max_length=8, description="4-7 short responsibility bullets")


class JobDescription(BaseModel):
    title: str
    location: str
    work_mode: str
    summary: str
    responsibilities: list[str]
    must_have_skills: list[str] = Field(description="Tech skills asked for in at least a quarter of postings")
    nice_to_have_skills: list[str] = Field(description="Other common tech skills")
    soft_skills: list[str]
    salary_band: SalaryBand


def common_phrases(postings, limit=25):
    """Responsibility-like sentences that start with an action verb, most common first."""
    counts, examples = Counter(), {}
    for p in postings:
        text = f"{p.get('description') or ''}\n{p.get('skills_text') or ''}"
        for part in re.split(r"[\n•·;]|(?<=[.!?])\s+", text):
            part = part.strip(" -*–\t").rstrip(".")
            words = part.split()
            if 4 <= len(words) <= 25 and words[0].lower() in ACTION_VERBS:
                key = " ".join(w.lower() for w in words[:6])
                counts[key] += 1
                examples.setdefault(key, part)
    return [examples[k] for k, _ in counts.most_common(limit)]


def _skills(stats):
    tech = stats.get("tech_skills") or stats.get("skills") or []
    must = [s["skill"] for s in tech if s["share"] >= MUST_HAVE_SHARE][:6] or [s["skill"] for s in tech[:3]]
    nice = [s["skill"] for s in tech if s["skill"] not in must][:5]
    soft = [s["skill"] for s in (stats.get("soft_skills") or [])[:5]]
    return must, nice, soft


def _salary_band(brief, stats):
    band = (brief.get("recommendations") or {}).get("salary_band") or {}
    salary = stats.get("salary") or {}
    if band.get("min") is not None or band.get("max") is not None:
        return SalaryBand(min=band.get("min"), max=band.get("max"), currency=band.get("currency") or salary.get("currency", "INR"))
    has_pay = salary.get("median") is not None
    return SalaryBand(min=salary.get("p25") if has_pay else None, max=salary.get("p75") if has_pay else None,
                      currency=salary.get("currency") or "INR")


def _work_mode(extra):
    remote = extra.get("remote")
    if remote in (True, "true", "yes"):
        return "Remote"
    return str(remote).capitalize() if remote else "Not specified"


def build_jd(values, llm=None):
    """(JobDescription, grounding) for a finished run's state `values`."""
    brief, stats = values.get("brief") or {}, values.get("stats") or {}
    rec = brief.get("recommendations") or {}
    title = rec.get("job_title") or values.get("role") or "Role"
    location = stats.get("location") or values.get("location") or ""
    must, nice, soft = _skills(stats)
    phrases = common_phrases(values.get("postings") or [])

    messages = [
        SystemMessage(
            "Write the summary and responsibilities of a job description. Base the responsibilities on the "
            "phrases common in real postings for this role, reworded and de-duplicated. Don't mention pay, "
            "skills lists or numbers (those are added separately). " + DATA_RULE
        ),
        HumanMessage(as_data("stats", {"title": title, "location": location, "brief_summary": brief.get("summary"),
                                       "must_have_skills": must, "common_phrases": phrases})),
    ]
    try:
        draft = structured(llm or get_llm(fast=True), JDDraft, messages)
        summary, duties = draft.summary, draft.responsibilities
    except Exception:
        # No LLM: the most common phrases as they are, or a plain line per top skill
        summary = f"We are hiring a {title} in {location}."
        duties = phrases[:6] or [f"Use {s} in day-to-day work." for s in must[:4]]

    ground = grounding_values(stats)
    kept_summary = [s for s in split_sentences(summary) if not unverified_numbers(s, ground)]
    kept_duties = [d for d in duties if not unverified_numbers(d, ground)]
    removed = len(split_sentences(summary)) - len(kept_summary) + len(duties) - len(kept_duties)
    jd = JobDescription(
        title=title, location=location, work_mode=_work_mode(values.get("extra") or {}),
        summary=" ".join(kept_summary) or f"We are hiring a {title} in {location}.",
        responsibilities=kept_duties or [f"Use {s} in day-to-day work." for s in must[:4]],
        must_have_skills=must, nice_to_have_skills=nice, soft_skills=soft,
        salary_band=_salary_band(brief, stats),
    )
    texts = [jd.title, jd.summary, *jd.responsibilities, *jd.must_have_skills, *jd.nice_to_have_skills]
    numbers = [n for t in texts for n in find_numbers(t)]
    numbers += [{"value": float(v), "half": 0.5, "percent": False} for v in (jd.salary_band.min, jd.salary_band.max) if v is not None]
    grounding = {"checked": len(numbers), "grounded": sum(is_grounded(n, ground) for n in numbers), "removed": removed}
    return jd, grounding


def to_markdown(jd):
    band = jd.salary_band
    pay = (f"{band.min:,.0f} - {band.max:,.0f} {band.currency} a year" if band.min is not None and band.max is not None
           else "To be discussed (too few postings disclose pay)")
    lines = [f"# {jd.title}", "", f"**Location:** {jd.location}  ", f"**Work mode:** {jd.work_mode}  ",
             f"**Salary:** {pay}", "", "## About the role", jd.summary, "", "## What you'll do"]
    lines += [f"- {r}" for r in jd.responsibilities]
    lines += ["", "## Must have"] + [f"- {s}" for s in jd.must_have_skills]
    if jd.nice_to_have_skills:
        lines += ["", "## Nice to have"] + [f"- {s}" for s in jd.nice_to_have_skills]
    if jd.soft_skills:
        lines += ["", "## How you work"] + [f"- {s}" for s in jd.soft_skills]
    return "\n".join(lines) + "\n"
