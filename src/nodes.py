import json

from langchain_core.messages import HumanMessage, SystemMessage
from langgraph.types import interrupt

from src.llm import get_llm, invoke_with_retry, structured
from src.schemas import (
    ClarityCheck,
    Insight,
    MarketBrief,
    Recommendations,
    RunNotes,
    SalaryBand,
    SearchPlan,
    SkillBatch,
)
from src.state import AgentState
from src.tools import dedupe, search_jobs
from src.utils import (
    COUNTRY_CURRENCY,
    FX_TO_INR,
    confidence_for,
    count_skills,
    demand_stats,
    outlook_hint,
    safe_node,
    salary_stats,
)

MAX_ANALYSED = 300
SKILL_BATCH_SIZE = 20
SENIORITY_WORDS = {"senior", "sr", "sr.", "junior", "jr", "jr.", "lead", "principal", "staff", "head", "chief"}
# Words that don't say anything about what the job actually is
FILLER_WORDS = SENIORITY_WORDS | {"the", "and", "or", "of", "for", "in", "a", "an", "to", "with", "i", "ii", "iii", "-", "&", "/"}


def _request_context(state):
    return json.dumps(
        {
            "role": state.get("role", ""),
            "location": state.get("location", ""),
            "extra": state.get("extra", {}),
            "answers": state.get("answers", {}),
        },
        indent=2,
    )


def intake(state: AgentState):
    return {
        "role": state.get("role", "").strip(),
        "location": state.get("location", "").strip(),
        "extra": state.get("extra") or {},
        "answers": state.get("answers") or {},
        "clarify_rounds": 0,
        "retry_count": 0,
        "postings": [],
    }


def check_clarity(state: AgentState):
    if state.get("clarify_rounds", 0) >= 2:
        return {
            "needs_clarification": False,
            "questions": [],
            "run_notes": ["Request still vague after 2 rounds, proceeded with assumptions."],
        }

    messages = [
        SystemMessage(
            "You check if a hiring request is specific enough to research the job market. "
            "It is unclear if the role is ambiguous (e.g. 'Engineer', 'Manager') or the location is "
            "broad or ambiguous (e.g. 'Texas', 'Remote', 'Springfield'). Take the user's answers into "
            "account. Answers like 'no preference', 'idk' or 'any' count as answered: pick a sensible "
            "default yourself, mention it in reason as an assumption, and do not ask about it again. "
            "If still unclear, ask at most 3 short questions that would fix it."
        ),
        HumanMessage(_request_context(state)),
    ]
    try:
        check = structured(get_llm(), ClarityCheck, messages)
    except Exception as e:
        return {
            "needs_clarification": False,
            "questions": [],
            "errors": [f"check_clarity: {e}"],
            "run_notes": ["Clarity check failed, proceeded with the request as given."],
        }

    needs = not check.is_clear and bool(check.questions)
    result = {"needs_clarification": needs, "questions": check.questions[:3] if needs else []}
    if not needs and state.get("answers"):
        result["run_notes"] = [f"Clarity check: {check.reason}"]
    return result


def ask_user(state: AgentState):
    questions = state.get("questions", [])
    reply = interrupt({"questions": questions})

    # Expect {question: answer}; accept a list of answers or one string too
    if isinstance(reply, dict):
        new_answers = {str(k): str(v) for k, v in reply.items()}
    elif isinstance(reply, list):
        new_answers = dict(zip(questions, map(str, reply)))
    else:
        new_answers = {" / ".join(questions): str(reply)}

    qa = "; ".join(f"{q} -> {a}" for q, a in new_answers.items())
    return {
        "answers": {**state.get("answers", {}), **new_answers},
        "clarify_rounds": state.get("clarify_rounds", 0) + 1,
        "run_notes": [f"Asked: {qa}"],
    }


@safe_node
def plan_search(state: AgentState):
    messages = [
        SystemMessage(
            "Plan a job search on Adzuna for this hiring request. Give 2-4 job title variants that "
            "employers actually use, the city or region to search, and the Adzuna country code "
            "('in', 'us' or 'gb'). Default to max_days_old=30 and target_count=100."
        ),
        HumanMessage(_request_context(state)),
    ]
    try:
        plan = structured(get_llm(), SearchPlan, messages).model_dump()
    except Exception as e:
        plan = {
            "titles": [state["role"]],
            "location": state["location"],
            "country": "in",
            "max_days_old": 30,
            "target_count": 60,
        }
        return {
            "search_plan": {**plan, "pages": 1},
            "errors": [f"plan_search: {e}"],
            "run_notes": ["Search planning failed, used a default plan (role as title, country 'in')."],
        }
    return {"search_plan": {**plan, "pages": 1}}


def _run_search(args, plan):
    # Keep the model's title/location but enforce the plan's limits
    args = {
        **args,
        "country": plan["country"],
        "max_days_old": plan["max_days_old"],
        "pages": plan.get("pages", 1),
    }
    return search_jobs.invoke(args)


def _words(text):
    return {w for w in text.lower().replace(",", " ").split() if w not in FILLER_WORDS}


def _relevant(postings, titles):
    """Keep postings whose title shares at least one real word with a planned title."""
    wanted = set().union(*(_words(t) for t in titles)) if titles else set()
    if not wanted:
        return postings
    return [p for p in postings if _words(p.get("title", "")) & wanted]


@safe_node
def fetch_postings(state: AgentState):
    plan = state["search_plan"]
    prompt = (
        f"Call search_jobs once for each of these titles: {plan['titles']}. "
        f"Use location={plan['location']!r}, country={plan['country']!r}, "
        f"max_days_old={plan['max_days_old']}, pages={plan.get('pages', 1)}."
    )

    calls = []
    try:
        ai = invoke_with_retry(get_llm().bind_tools([search_jobs]), [HumanMessage(prompt)])
        calls = [c["args"] for c in ai.tool_calls if c["name"] == "search_jobs"]
    except Exception:
        pass  # fall back to calling the tool directly below
    if not calls:
        calls = [{"title": t, "location": plan["location"]} for t in plan["titles"]]

    postings, errors = list(state.get("postings", [])), []
    for args in calls:
        result = _run_search(args, plan)
        postings.extend(result["postings"])
        if result["error"]:
            errors.append(f"search_jobs({args.get('title')}): {result['error']}")

    unique = dedupe(postings)
    relevant = _relevant(unique, plan["titles"])
    return {
        "postings": relevant,
        "errors": errors,
        "run_notes": [
            f"Fetched {len(unique)} unique postings for {len(calls)} title(s), "
            f"dropped {len(unique) - len(relevant)} with unrelated titles."
        ],
    }


def broaden(state: AgentState):
    plan = dict(state["search_plan"])
    retry = state.get("retry_count", 0) + 1
    changes = []

    if retry == 1:
        plan["max_days_old"] = 60
        plan["pages"] = 2
        changes.append("looked back 60 days, fetched 2 pages")
        generic = " ".join(w for w in state["role"].split() if w.lower() not in SENIORITY_WORDS)
        if generic and generic.lower() not in [t.lower() for t in plan["titles"]]:
            plan["titles"] = plan["titles"] + [generic]
            changes.append(f"added title '{generic}'")
    else:
        # Drop the city part, e.g. "Austin, Texas" -> "Texas"; a single place means the whole country
        parts = [p.strip() for p in plan["location"].split(",")]
        wider = ", ".join(parts[1:])
        changes.append(f"widened location from '{plan['location']}' to '{wider or plan['country'].upper()}'")
        plan["location"] = wider

    return {
        "search_plan": plan,
        "retry_count": retry,
        "run_notes": [f"Too few postings, retry {retry}: " + "; ".join(changes) + "."],
    }


def _extract_skills(postings):
    llm = get_llm(fast=True)
    skills_by_id, errors = {}, []
    for i in range(0, len(postings), SKILL_BATCH_SIZE):
        batch = [
            {"id": p["id"], "title": p["title"], "description": p["description"]}
            for p in postings[i : i + SKILL_BATCH_SIZE]
        ]
        messages = [
            SystemMessage(
                "For each job posting, list the concrete skills, tools and technologies it asks for. "
                "Use short names (e.g. 'python', 'sql', 'stakeholder management'). "
                "Return one item per posting, with its id copied exactly."
            ),
            HumanMessage(json.dumps(batch)),
        ]
        try:
            result = structured(llm, SkillBatch, messages)
            skills_by_id.update({item.id: item.skills for item in result.items})
        except Exception as e:
            errors.append(f"skill extraction batch {i // SKILL_BATCH_SIZE + 1}: {e}")
    return skills_by_id, errors


@safe_node
def analyse(state: AgentState):
    postings = state.get("postings", [])[:MAX_ANALYSED]
    plan = state.get("search_plan", {})
    notes = []

    # Nothing to send to the LLM if the search came back empty
    skills_by_id, errors = _extract_skills(postings) if postings else ({}, [])

    from_cur = COUNTRY_CURRENCY.get(plan.get("country", "in"), "INR")
    to_cur = (state.get("extra", {}).get("currency") or from_cur).upper()
    if to_cur not in FX_TO_INR:
        errors.append(f"No FX rate for {to_cur}, reporting pay in {from_cur}.")
        to_cur = from_cur
    if to_cur != from_cur:
        rate = FX_TO_INR[from_cur] / FX_TO_INR[to_cur]
        notes.append(f"Converted pay from {from_cur} to {to_cur} at a fixed rate of 1 {from_cur} = {rate:.4g} {to_cur}.")

    stats = {
        "role": state.get("role"),
        "location": plan.get("location") or state.get("location"),
        "postings_analysed": len(postings),
        "postings_with_skills": len(skills_by_id),
        "demand": demand_stats(postings),
        "salary": salary_stats(postings, from_cur, to_cur),
        "top_skills": count_skills(skills_by_id.values()),
    }
    return {"stats": stats, "errors": errors, "run_notes": notes}


def _run_notes(state, n, extra_assumptions=()):
    answers = state.get("answers", {})
    return RunNotes(
        questions_asked=list(answers.keys()),
        answers=answers,
        postings_analysed=n,
        assumptions=state.get("run_notes", []) + list(extra_assumptions),
    )


def _fallback_brief(state, stats, n, hint, errors):
    """Brief built in code from whatever stats exist, used when the LLM can't write one."""
    role, location = state.get("role", ""), state.get("location", "")
    if not stats:
        summary = f"The analysis for {role} in {location} failed, so no market figures are available."
    elif n == 0:
        summary = f"Not enough postings found for {role} in {location} to describe the market."
    else:
        summary = f"Automatic write-up failed. The figures below come straight from {n} postings for {role} in {location}."

    demand = stats.get("demand", {})
    salary = stats.get("salary", {})
    skills = stats.get("top_skills", [])
    insights = []
    if demand.get("count"):
        insights.append(Insight(
            dimension="demand",
            text=f"{demand['count']} postings found, {demand.get('posted_last_7d', 0)} of them in the last 7 days.",
            confidence=confidence_for(demand["count"]), postings_count=demand["count"],
        ))
    if salary.get("median") is not None:
        insights.append(Insight(
            dimension="compensation",
            text=f"Median disclosed pay is {salary['median']:,} {salary['currency']} a year "
                 f"(middle half: {salary['p25']:,} - {salary['p75']:,}).",
            confidence=confidence_for(salary["n_with_pay"]), postings_count=salary["n_with_pay"],
        ))
    if skills:
        with_skills = stats.get("postings_with_skills", n)
        insights.append(Insight(
            dimension="skills",
            text="Most requested skills: " + ", ".join(f"{s} ({c})" for s, c in skills[:5]) + ".",
            confidence=confidence_for(with_skills), postings_count=with_skills,
        ))

    titles = state.get("search_plan", {}).get("titles") or [role]
    currency = salary.get("currency") or state.get("extra", {}).get("currency") or "INR"
    brief = MarketBrief(
        summary=summary,
        insights=insights,
        recommendations=Recommendations(
            job_title=titles[0],
            salary_band=SalaryBand(min=None, max=None, currency=currency),
            lead_skills=[s for s, _ in skills[:5]],
        ),
        hiring_outlook=hint[0],
        outlook_reason=hint[1],
        run_notes=_run_notes(state, n, [f"Error: {e}" for e in errors]),
    )
    return brief.model_dump()


def write_brief(state: AgentState):
    stats = state.get("stats") or {}
    n = stats.get("postings_analysed", 0)
    hint = outlook_hint(stats.get("demand", {}), stats.get("salary", {}), n)
    errors = list(state.get("errors", []))

    if n == 0:
        return {"brief": _fallback_brief(state, stats, n, hint, errors)}

    messages = [
        SystemMessage(
            "You write a short job market brief for a hiring manager. Rules:\n"
            "- Use ONLY the numbers in the stats. Never invent figures, companies or skills.\n"
            "- If salary median is null, say pay data is too thin and leave the salary band null.\n"
            "- Give one or more insights for each dimension: demand, compensation, skills. "
            "postings_count is how many postings the insight rests on.\n"
            f"- Suggested hiring outlook from simple rules: {hint[0]} ({hint[1]}) "
            "You may disagree, but then explain why in outlook_reason.\n"
            + ("- Data is thin (under 30 postings): say so in the summary.\n" if n < 30 else "")
        ),
        HumanMessage(
            json.dumps({"stats": stats, "run_notes": state.get("run_notes", [])}, indent=2, default=str)
        ),
    ]
    try:
        brief = structured(get_llm(), MarketBrief, messages)
    except Exception as e:
        error = f"write_brief: {e}"
        return {"brief": _fallback_brief(state, stats, n, hint, errors + [error]), "errors": [error]}

    for insight in brief.insights:
        insight.confidence = confidence_for(insight.postings_count)
    brief.run_notes = _run_notes(state, n, brief.run_notes.assumptions)
    return {"brief": brief.model_dump()}
