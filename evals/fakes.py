"""Deterministic stand-ins for every LLM call, so the evals run offline and in CI without keys.
They behave like a reasonable model: ask about vague requests, plan from the answers, judge postings with
the same rules a person would, and write a brief whose first draft has one invented number (to exercise
the grounding guardrail)."""
import json
import re

from langchain_core.messages import AIMessage

from src.jd import JDDraft, common_phrases
from src.schemas import (
    ClarityCheck,
    InsightBatch,
    Insight,
    MarketBrief,
    PostingInsight,
    Recommendations,
    RunNotes,
    SalaryBand,
    SearchPlan,
)
from src.utils import SOFT_SKILLS, extract_skills_keyword, from_data, normalise_skill, seniority_from_text

VAGUE_ROLES = {"engineer", "developer", "manager", "analyst", "consultant"}
BROAD_PLACES = {"texas": "us", "india": "in", "usa": "us", "remote": "us", "california": "us"}
DEFAULT_TITLE = {"engineer": "Software Engineer", "developer": "Full Stack Developer", "analyst": "Data Analyst"}
DEFAULT_CITY = {"texas": "Austin", "india": "Mumbai", "usa": "New York", "california": "San Francisco"}
US_PLACES = ("texas", "austin", "new york", "california", "san francisco", "usa")
NON_ANSWERS = {"", "idk", "no preference", "any", "dont know", "don't know", "not sure", "none"}
INVENTED = "Expect around 777 applicants per opening."


def _non_answer(text):
    return " ".join(str(text or "").lower().replace("'", "").split()) in NON_ANSWERS


def _tagged(text, tag):
    m = re.search(rf"<{tag}>\n(.*?)\n</{tag}>", text, re.S)
    return json.loads(m.group(1)) if m else None


class FakeLLM:
    def __init__(self, stubborn=False):
        self.stubborn = stubborn  # keep the invented number even when asked to fix it
        self.prompts = []

    # ---- structured(llm, schema, messages) ----
    def structured(self, llm, schema, messages, retries=2):
        self.prompts.append("\n".join(m.content for m in messages))
        handler = {
            ClarityCheck: self.clarity, SearchPlan: self.plan, InsightBatch: self.insights,
            MarketBrief: self.brief, JDDraft: self.jd,
        }[schema]
        return handler(messages)

    def clarity(self, messages):
        req = json.loads(messages[-1].content)
        role, place, answers = req["role"].lower().strip(), req["location"].lower().strip(), req.get("answers") or {}
        if answers:
            return ClarityCheck(is_clear=True, questions=[], reason="Answered; defaults used for anything left open.")
        questions = []
        if role in VAGUE_ROLES:
            questions.append(f"What kind of {role}: software, data, or something else?")
        if place in BROAD_PLACES:
            questions.append(f"Which city in {req['location']}?")
        return ClarityCheck(is_clear=not questions, questions=questions, reason="Role or place is broad." if questions else "Clear.")

    def plan(self, messages):
        req = json.loads(messages[-1].content)
        role, place = req["role"].strip(), req["location"].strip()
        answers = list((req.get("answers") or {}).values())
        title = role
        if role.lower() in VAGUE_ROLES:
            kind = answers[0] if answers and not _non_answer(answers[0]) else None
            title = f"{kind.title()} {role.title()}" if kind else DEFAULT_TITLE.get(role.lower(), role)
        city = place
        if place.lower() in BROAD_PLACES:
            given = answers[-1] if answers and not _non_answer(answers[-1]) else DEFAULT_CITY.get(place.lower())
            city = f"{given}, {place}" if place.lower() == "texas" else given
        seniority = (req.get("extra") or {}).get("seniority")
        titles = [f"{seniority.title()} {title}", title] if seniority else [title]
        country = "us" if any(p in city.lower() for p in US_PLACES) else "in"
        return SearchPlan(titles=titles, location=city, country=country, max_days_old=30, target_count=100)

    def insights(self, messages):
        system, batch = messages[0].content, from_data(messages[1].content)
        wanted = set(re.findall(r"[a-z]+", " ".join(re.findall(r"(?:Requested role|Searched titles|Clarified): (.*)", system)).lower()))
        wanted -= {"senior", "junior", "lead", "the", "and", "of", "in", "what", "kind", "which", "city", "or", "something", "else"}
        items = []
        for b in batch:
            text = f"{b.get('description', '')} {b.get('experience', '')}"
            skills = extract_skills_keyword(f"{b['title']} {b.get('description', '')}")
            items.append(PostingInsight(
                id=b["id"],
                relevant=bool(set(re.findall(r"[a-z]+", b["title"].lower())) & wanted),
                seniority=seniority_from_text(b["title"], text),
                tech_skills=[s for s in skills if normalise_skill(s) not in SOFT_SKILLS],
                soft_skills=[s for s in skills if normalise_skill(s) in SOFT_SKILLS],
            ))
        return InsightBatch(items=items)

    def brief(self, messages):
        data = from_data(messages[1].content)
        stats, retry = data["stats"], len(messages) > 2
        n, demand, salary = stats["postings_analysed"], stats["demand"], stats["salary"]
        tech = stats.get("tech_skills") or []
        summary = f"{n} postings for {stats['role']} in {stats['location']} were analysed."
        if not retry or self.stubborn:
            summary += " " + INVENTED
        insights = [Insight(dimension="demand", text=f"{demand['posted_last_7d']} of {demand['count']} postings are from the last 7 days.",
                            confidence="High", postings_count=demand["count"])]
        if salary.get("median") is not None:
            insights.append(Insight(dimension="compensation", text=f"Median pay is {salary['median']:,} {salary['currency']} a year.",
                                    confidence="Low", postings_count=salary["n_with_pay"]))
        else:
            insights.append(Insight(dimension="compensation", text="Pay data is too thin to give a figure.", confidence="Low", postings_count=salary["n_with_pay"]))
        if tech:
            insights.append(Insight(dimension="skills", text=f"{tech[0]['skill']} appears in {tech[0]['postings']} postings.",
                                    confidence="High", postings_count=tech[0]["postings"]))
        has_pay = salary.get("median") is not None
        return MarketBrief(
            summary=summary,
            insights=insights,
            recommendations=Recommendations(
                job_title=stats["role"] or "Role",
                salary_band=SalaryBand(min=salary["p25"] if has_pay else None, max=salary["p75"] if has_pay else None, currency=salary["currency"]),
                lead_skills=[s["skill"] for s in tech[:3]] + ["communication"],  # soft skill: must be filtered out
            ),
            hiring_outlook=stats["outlook_hint"]["label"],
            outlook_reason=stats["outlook_hint"]["reason"],
            run_notes=RunNotes(postings_analysed=n),
        )

    def jd(self, messages):
        data = _tagged(messages[1].content, "stats")
        duties = (data.get("common_phrases") or [])[:5] or ["Build reports for the business."]
        duties = [*duties, "Own 913 dashboards end to end."]  # invented number: must be dropped
        while len(duties) < 3:
            duties.append("Work with the team on priorities.")
        return JDDraft(summary=f"We are hiring a {data['title']} in {data['location']}.", responsibilities=duties[:8])

    # ---- invoke_with_retry(runnable, messages) ----
    def invoke(self, runnable, messages, retries=2):
        self.prompts.append("\n".join(m.content for m in messages))
        if "follow-up question" not in messages[0].content:
            raise RuntimeError("tool calling isn't faked; fetch_postings calls the tool directly")
        text = messages[-1].content
        stats, cards = _tagged(text, "stats") or {}, _tagged(text, "postings") or []
        tech = stats.get("tech_skills") or []
        if not cards or not tech:
            return AIMessage(content="That is not in the data.")
        first = cards[0]
        return AIMessage(content=f"{tech[0]['skill']} is the most requested skill, in {tech[0]['postings']} postings. "
                                 f"For example {first['title']} at {first['company']} [{first['ref']}].")
