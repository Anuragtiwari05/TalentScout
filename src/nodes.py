import json
import os
from collections import Counter

from langchain_core.messages import HumanMessage, SystemMessage
from langgraph.config import get_config, get_store
from langgraph.types import interrupt

import src.llm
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
    extract_skills_keyword,
    normalise_skill,
    outlook_hint,
    safe_node,
    salary_stats,
)

ON_VERCEL = bool(os.getenv("VERCEL"))
# Fewer on Vercel so a run fits in its time budget; MAX_ANALYSE overrides either default
MAX_ANALYSED = int(os.getenv("MAX_ANALYSE") or (30 if ON_VERCEL else 300))
# 20 postings per call went over Groq's free-tier 8k tokens-per-minute limit
SKILL_BATCH_SIZE = 15 if ON_VERCEL else 8  # bigger batches on Vercel: fewer calls, faster run
SENIORITY_WORDS = {"senior", "sr", "sr.", "junior", "jr", "jr.", "lead", "principal", "staff", "head", "chief"}
# Words that don't say anything about what the job actually is
FILLER_WORDS = SENIORITY_WORDS | {"the", "and", "or", "of", "for", "in", "a", "an", "to", "with", "i", "ii", "iii", "-", "&", "/"}
OUTLOOKS = ("Favourable", "Competitive", "Hard to fill")
TITLE_SENIORITY = {"junior": "Junior", "mid": "Mid-Level", "senior": "Senior", "lead": "Lead"}
# Common last-word swaps employers use for the same job
TITLE_SYNONYMS = {"developer": "Engineer", "engineer": "Developer", "programmer": "Developer",
                  "analyst": "Analytics Specialist", "manager": "Lead", "designer": "UI/UX Designer"}
# Preferences remembered per user between runs
SAVED_PREFS = ("currency", "seniority")


def _prefs_store():
    """(store, namespace) for the current user, or (None, None) when the graph has no store."""
    try:
        store = get_store()
        user_id = get_config().get("configurable", {}).get("user_id") or "default"
    except Exception:
        return None, None
    return store, ("prefs", str(user_id))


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
    extra, notes, errors = dict(state.get("extra") or {}), [], []

    # Fill in currency/seniority from last time if this request leaves them out
    store, namespace = _prefs_store()
    if store is not None:
        try:
            item = store.get(namespace, "defaults")
        except Exception as e:
            item = None
            errors.append(f"intake: could not load saved preferences: {e}")
        saved = item.value if item else {}
        for key in SAVED_PREFS:
            if not extra.get(key) and saved.get(key):
                extra[key] = saved[key]
                notes.append(f"Used saved preference: {key}={saved[key]}")

    return {
        "role": state.get("role", "").strip(),
        "location": state.get("location", "").strip(),
        "extra": extra,
        "answers": state.get("answers") or {},
        "clarify_rounds": 0,
        "retry_count": 0,
        "postings": [],
        "run_notes": notes,
        "errors": errors,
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
    reply = interrupt({"type": "questions", "questions": questions})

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


def title_variants(role, seniority=None, titles=()):
    """Make sure we search 2-4 titles: keep the given ones, then add seniority + role and a common synonym."""
    role = " ".join(w[:1].upper() + w[1:] for w in role.split())  # not .title(), which turns AI into Ai
    out = [" ".join(str(t).split()) for t in titles if str(t).strip()] or [role]
    generic = " ".join(w for w in role.split() if w.lower() not in SENIORITY_WORDS) or role
    candidates = [role, generic]
    if seniority and seniority.lower() in TITLE_SENIORITY:
        candidates.append(f"{TITLE_SENIORITY[seniority.lower()]} {generic}")
    words = generic.split()
    if words and words[-1].lower() in TITLE_SYNONYMS:
        candidates.append(" ".join(words[:-1] + [TITLE_SYNONYMS[words[-1].lower()]]))
    if not seniority:
        candidates.append(f"Senior {generic}")
    for t in candidates:
        if len(out) >= 2:
            break
        if t.lower() not in {x.lower() for x in out}:
            out.append(t)
    return out[:4]


@safe_node
def plan_search(state: AgentState):
    extra = state.get("extra", {})
    wishes = ", ".join(f"{k}: {extra[k]}" for k in ("seniority", "remote") if extra.get(k))
    messages = [
        SystemMessage(
            "Plan a job search for this hiring request. Give 2-4 job title variants that employers "
            "actually use (include the seniority in one of them if one is given), the city or region "
            "to search, and the two-letter country code ('in', 'us' or 'gb'). "
            "Default to max_days_old=30 and target_count=100."
            + (f" The hiring manager asked for {wishes}." if wishes else "")
        ),
        HumanMessage(_request_context(state)),
    ]
    seniority = extra.get("seniority")
    try:
        plan = structured(get_llm(), SearchPlan, messages).model_dump()
    except Exception as e:
        plan = {
            "titles": title_variants(state["role"], seniority),
            "location": state["location"],
            "country": "in",
            "max_days_old": 30,
            "target_count": 60,
        }
        return {
            "search_plan": {**plan, "pages": 1},
            "errors": [f"plan_search: {e}"],
            "run_notes": [f"Search planning failed, used a default plan (titles {plan['titles']}, country 'in')."],
        }

    notes = []
    if len(plan["titles"]) < 2:
        plan["titles"] = title_variants(state["role"], seniority, plan["titles"])
        notes.append(f"The plan had one title, added variants: {plan['titles']}.")
    return {"search_plan": {**plan, "pages": 1}, "run_notes": notes}


def _edited_plan(reply, plan):
    """Merge the user's edits into the plan, keeping only sensible values."""
    plan = dict(plan)
    titles = reply.get("titles")
    if isinstance(titles, str):
        titles = titles.split(",")
    if isinstance(titles, list):
        titles = [str(t).strip() for t in titles if str(t).strip()]
        if titles:
            plan["titles"] = titles[:6]
    if isinstance(reply.get("location"), str) and reply["location"].strip():
        plan["location"] = reply["location"].strip()
    try:
        plan["max_days_old"] = min(max(int(reply["max_days_old"]), 1), 365)
    except (KeyError, TypeError, ValueError):
        pass
    return plan


def approve_plan(state: AgentState):
    """Optional pause: show the search plan and let the user approve ("ok") or edit it."""
    plan = state.get("search_plan")
    if not state.get("approve_plan") or not plan:
        return {}

    reply = interrupt({"type": "plan", "plan": plan})
    if isinstance(reply, dict) and reply:
        edited = _edited_plan(reply, plan)
        if edited != plan:
            return {
                "search_plan": edited,
                "run_notes": [
                    f"User edited plan: titles {edited['titles']}, location '{edited['location']}', "
                    f"last {edited['max_days_old']} days."
                ],
            }
    return {"run_notes": ["User approved plan."]}


def _run_search(args, plan, retry=0):
    # Keep the model's title/location but enforce the plan's limits
    args = {
        **args,
        "country": plan["country"],
        "max_days_old": plan["max_days_old"],
        "pages": plan.get("pages", 1),
        "always_fallback": retry > 0,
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
    # Every planned title gets searched, even if the model made fewer calls than asked
    asked = {str(c.get("title", "")).lower() for c in calls}
    calls += [{"title": t, "location": plan["location"]} for t in plan["titles"] if t.lower() not in asked]

    postings, errors, sources = list(state.get("postings", [])), [], Counter()
    for args in calls:
        result = _run_search(args, plan, state.get("retry_count", 0))
        postings.extend(result["postings"])
        sources.update(result.get("sources_used") or {})
        if result["error"]:
            errors.append(f"search_jobs({args.get('title')}): {result['error']}")

    unique = dedupe(postings)
    relevant = _relevant(unique, plan["titles"])
    return {
        "postings": relevant,
        "errors": errors,
        "run_notes": [
            "Sources: " + ", ".join(f"{name} ({count})" for name, count in sources.items()),
            f"Removed {len(postings) - len(unique)} duplicates",
            f"Fetched {len(unique)} unique postings for {len(calls)} title(s), "
            f"dropped {len(unique) - len(relevant)} with unrelated titles.",
        ],
    }


def broaden(state: AgentState):
    plan = dict(state["search_plan"])
    retry = state.get("retry_count", 0) + 1
    changes = []

    if retry == 1:
        plan["max_days_old"] = 60
        plan["pages"] = 1 if ON_VERCEL else 2  # one page on Vercel to save time
        changes.append(f"looked back 60 days, fetched {plan['pages']} page(s)")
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
        # Real ids are ~400-character strings the model had to copy back, which cost tokens
        # (hitting Groq's rate limit) and got mangled. Send "1".."8" and map back here.
        chunk = postings[i : i + SKILL_BATCH_SIZE]
        # skills_text is the requirements part of the full description; the title alone if there's none
        batch = []
        for k, p in enumerate(chunk, 1):
            text = p.get("skills_text") or p.get("description")
            batch.append({"id": str(k), "title": p["title"], **({"description": text} if text else {})})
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
            by_short_id = {item.id.strip(): item.skills for item in result.items}
            if set(by_short_id) <= {b["id"] for b in batch}:
                skills_by_id.update({p["id"]: by_short_id.get(str(k), []) for k, p in enumerate(chunk, 1)})
            elif len(result.items) == len(chunk):  # ids garbled but one item per posting: match by order
                skills_by_id.update({p["id"]: item.skills for p, item in zip(chunk, result.items)})
            else:
                errors.append(f"skill extraction batch {i // SKILL_BATCH_SIZE + 1}: answer ids didn't match the postings")
        except Exception as e:
            errors.append(f"skill extraction batch {i // SKILL_BATCH_SIZE + 1}: {type(e).__name__}: {e}")
    return skills_by_id, errors


@safe_node
def analyse(state: AgentState):
    postings = state.get("postings", [])[:MAX_ANALYSED]
    n = len(postings)
    plan = state.get("search_plan", {})
    notes = []

    # LLM skills and keyword skills on every posting, merged and counted once per posting.
    # If an LLM batch fails, that batch still has its keyword skills.
    llm_skills, errors = _extract_skills(postings) if postings else ({}, [])
    skill_sets = []
    for p in postings:
        keyword = p.get("keyword_skills") or extract_skills_keyword(f"{p.get('title')} {p.get('description')}")
        skill_sets.append({normalise_skill(s) for s in [*llm_skills.get(p["id"], []), *keyword] if s and s.strip()})
    keyword_only = sum(1 for p in postings if not llm_skills.get(p["id"]))
    if keyword_only:
        notes.append(f"Skills for {keyword_only} postings came from keyword matching only (the LLM returned none).")

    from_cur = COUNTRY_CURRENCY.get(plan.get("country", "in"), "INR")
    to_cur = (state.get("extra", {}).get("currency") or from_cur).upper()
    if to_cur not in FX_TO_INR:
        errors.append(f"No FX rate for {to_cur}, reporting pay in {from_cur}.")
        to_cur = from_cur

    salary = salary_stats(postings, from_cur, to_cur)
    for cur, count in salary["conversions"].items():
        rate = FX_TO_INR[cur] / FX_TO_INR[to_cur]
        notes.append(f"Converted pay for {count} postings from {cur} to {to_cur} at a fixed rate of 1 {cur} = {rate:.4g} {to_cur}.")
    if salary["n_parsed_from_text"]:
        notes.append(f"Pay for {salary['n_parsed_from_text']} postings was parsed from the job description text, not structured fields.")
    if salary["median"] is None and n:
        notes.append(f"No pay range: {salary['reason']}.")

    stats = {
        "role": state.get("role"),
        "location": plan.get("location") or state.get("location"),
        "postings_analysed": n,
        "postings_with_skills": sum(1 for s in skill_sets if s),
        "demand": demand_stats(postings),
        "salary": salary,
        "skills": [
            {"skill": skill, "postings": count, "share": round(count / n, 2)}
            for skill, count in count_skills(skill_sets)
        ],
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
    skills = [(s["skill"], s["postings"]) for s in stats.get("skills", [])]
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


def _save_prefs(state):
    """Remember currency and seniority for this user's next run. Returns a list of errors."""
    store, namespace = _prefs_store()
    extra = state.get("extra") or {}
    prefs = {k: extra[k] for k in SAVED_PREFS if extra.get(k)}
    if store is None or not prefs:
        return []
    try:
        item = store.get(namespace, "defaults")
        store.put(namespace, "defaults", {**(item.value if item else {}), **prefs})
    except Exception as e:
        return [f"write_brief: could not save preferences: {e}"]
    return []


def write_brief(state: AgentState):
    result = _write_brief(state)
    errors = _save_prefs(state)
    if errors:
        result["errors"] = result.get("errors", []) + errors
    return result


def _write_brief(state):
    stats = state.get("stats") or {}
    n = stats.get("postings_analysed", 0)
    hint = outlook_hint(stats.get("demand", {}), stats.get("salary", {}), n, stats.get("skills"))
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

    # Every brief gets exactly one valid outlook and a reason; fall back to the rule-based hint
    if brief.hiring_outlook not in OUTLOOKS or not (brief.outlook_reason or "").strip():
        brief.hiring_outlook, brief.outlook_reason = hint

    for insight in brief.insights:
        insight.confidence = confidence_for(insight.postings_count)
    model_note = f"Model used: {src.llm.last_model_used}"
    brief.run_notes = _run_notes(state, n, [*brief.run_notes.assumptions, model_note])
    return {"brief": brief.model_dump(), "run_notes": [model_note]}
