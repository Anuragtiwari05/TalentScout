import json
import os
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

from langchain_core.messages import HumanMessage, SystemMessage
from langgraph.config import get_config, get_store
from langgraph.types import interrupt

import src.llm
from src import history
from src.llm import NoLLM, get_llm, invoke_with_retry, structured
from src.schemas import (
    ClarityCheck,
    Insight,
    MarketBrief,
    Recommendations,
    RunNotes,
    SalaryBand,
    InsightBatch,
    SearchPlan,
)
from src.state import AgentState
from src.tools import dedupe, search_jobs
from src.utils import (
    COUNTRY_CURRENCY,
    guess_country,
    FX_TO_INR,
    DATA_RULE,
    SOFT_SKILLS,
    as_data,
    confidence_for,
    demand_stats,
    extract_skills_keyword,
    find_numbers,
    grounding_values,
    is_grounded,
    normalise_seniority,
    normalise_skill,
    outlook_hint,
    safe_node,
    salary_stats,
    seniority_from_text,
    skill_table,
    split_sentences,
    split_skills,
    submit_in_context,
    unverified_numbers,
)

ON_VERCEL = bool(os.getenv("VERCEL"))
# Fewer on Vercel so a run fits in its time budget; MAX_ANALYSE overrides either default
MAX_ANALYSED = int(os.getenv("MAX_ANALYSE") or (30 if ON_VERCEL else 300))
# 20 postings per call went over Groq's free-tier 8k tokens-per-minute limit
SKILL_BATCH_SIZE = 15 if ON_VERCEL else 8  # bigger batches on Vercel: fewer calls, faster run
# Groq's free tier allows few requests and tokens per minute, so at most 3 batches talk to it at once
BATCH_SLOTS = threading.Semaphore(3)
FETCH_WORKERS = 4
# If the relevance check would drop more than this share, the model probably misread the role: keep everything
MAX_IRRELEVANT_SHARE = 0.75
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
    except NoLLM:
        return {"needs_clarification": False, "questions": [],
                "run_notes": ["No LLM key set: the request was used as given, without clarifying questions."]}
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
            "country": guess_country(state["location"]),
            "max_days_old": 30,
            "target_count": 60,
        }
        why = "No LLM key set" if isinstance(e, NoLLM) else "Search planning failed"
        return {
            "search_plan": {**plan, "pages": 1},
            "errors": [] if isinstance(e, NoLLM) else [f"plan_search: {e}"],
            "run_notes": [f"{why}, used a default plan (titles {plan['titles']}, country '{plan['country']}')."],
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

    # One search per title, up to 4 at a time; results are read back in the planned order
    with ThreadPoolExecutor(max_workers=FETCH_WORKERS) as pool:
        jobs = [submit_in_context(pool, _run_search, args, plan, state.get("retry_count", 0)) for args in calls]
        results = [job.result() for job in jobs]

    postings, errors, sources = list(state.get("postings", [])), [], Counter()
    for args, result in zip(calls, results):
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


def postings_to_analyse(state):
    return state.get("postings", [])[: state.get("max_analyse") or MAX_ANALYSED]


def make_batches(postings, size=SKILL_BATCH_SIZE):
    return [postings[i : i + size] for i in range(0, len(postings), size)]


def _role_context(state):
    """What "relevant" means for this run: the role, the planned titles and any clarifying answers."""
    lines = [f"Requested role: {state.get('role', '')}"]
    titles = (state.get("search_plan") or {}).get("titles")
    if titles:
        lines.append("Searched titles: " + ", ".join(titles))
    lines += [f"Clarified: {q} -> {a}" for q, a in (state.get("answers") or {}).items()]
    return "\n".join(lines)


@safe_node
def analyse(state: AgentState):
    """Start the analysis; graph.fan_out then sends one analyse_batch per batch, in parallel."""
    postings = postings_to_analyse(state)
    batches = make_batches(postings)
    note = f"Analysing {len(postings)} postings in {len(batches)} batch(es) of up to {SKILL_BATCH_SIZE}, at most 3 at a time."
    return {"analysis_started": time.time(), "run_notes": [note] if postings else []}


def batch_payloads(state):
    """What each analyse_batch gets through Send: its postings (trimmed) and the role to judge them against."""
    context = _role_context(state)
    return [
        {
            "batch_no": n,
            "role_context": context,
            "postings": [
                {k: p.get(k) for k in ("id", "title", "skills_text", "description", "experience_text")} for p in batch
            ],
        }
        for n, batch in enumerate(make_batches(postings_to_analyse(state)), 1)
    ]


def analyse_batch(payload: dict):
    """One LLM call for a batch: is each posting relevant, what level is it, which tech and soft skills."""
    chunk, n = payload["postings"], payload["batch_no"]
    # Real ids are ~400-character strings the model had to copy back, which cost tokens
    # and got mangled. Send "1".."8" and map back here.
    batch = []
    for k, p in enumerate(chunk, 1):
        item = {"id": str(k), "title": p["title"]}
        text = p.get("skills_text") or p.get("description")
        if text:
            item["description"] = text
        if p.get("experience_text"):
            item["experience"] = p["experience_text"]
        batch.append(item)
    messages = [
        SystemMessage(
            "For each job posting, decide:\n"
            "- relevant: true if it is for the requested role or a close variant, false if it's a different job.\n"
            "- seniority: intern, junior, mid, senior, lead or unknown. Judge from years of experience and "
            "duties such as leading a team, not just the title. 0-1 years junior, 2-4 mid, 5-9 senior, 10+ or "
            "managing people lead. unknown if there are no signals.\n"
            "- tech_skills: concrete tools, languages, technologies and methods (short names, e.g. 'python', 'sql').\n"
            "- soft_skills: people skills (e.g. 'communication', 'teamwork', 'leadership').\n"
            "Return one item per posting, with its id copied exactly.\n" + DATA_RULE + "\n\n" + payload["role_context"]
        ),
        HumanMessage(as_data("postings", batch)),
    ]
    items, error = {}, None
    try:
        with BATCH_SLOTS:
            result = structured(get_llm(fast=True), InsightBatch, messages)
        by_short_id = {item.id.strip(): item for item in result.items}
        if set(by_short_id) <= {b["id"] for b in batch}:
            matched = [(p, by_short_id.get(str(k))) for k, p in enumerate(chunk, 1)]
        elif len(result.items) == len(chunk):  # ids garbled but one item per posting: match by order
            matched = list(zip(chunk, result.items))
        else:
            matched, error = [], f"analyse batch {n}: answer ids didn't match the postings"
        items = {p["id"]: item.model_dump(exclude={"id"}) for p, item in matched if item}
    except NoLLM:
        error = None  # merge_analysis falls back to rules for every posting
    except Exception as e:
        error = f"analyse batch {n}: {type(e).__name__}: {e}"
    return {"batch_results": [{"batch_no": n, "items": items, "ok": error is None}], "errors": [error] if error else []}


def _seniority_filter(postings, levels, wanted):
    """Keep postings at the wanted level or of unknown level. Returns (kept, note)."""
    kept = [p for p in postings if levels[p["id"]] in (wanted, "unknown")]
    matching = sum(1 for p in kept if levels[p["id"]] == wanted)
    if not kept:
        return postings, f"No postings matched seniority '{wanted}', so all levels were kept."
    return kept, (f"Seniority filter ({wanted}): kept {matching} {wanted} and {len(kept) - matching} of unknown level, "
                  f"dropped {len(postings) - len(kept)} at other levels.")


@safe_node
def merge_analysis(state: AgentState):
    """Combine the batch answers, drop irrelevant postings (and other levels, if a seniority was asked for),
    then compute every number the brief may use."""
    postings = postings_to_analyse(state)
    plan, extra = state.get("search_plan", {}), state.get("extra", {})
    answers = {}
    for result in state.get("batch_results", []):
        answers.update(result["items"])
    notes, errors = [], []

    # Relevance: a posting the LLM didn't answer for is kept
    relevant = [p for p in postings if answers.get(p["id"], {}).get("relevant", True)]
    dropped = len(postings) - len(relevant)
    if postings and dropped / len(postings) > MAX_IRRELEVANT_SHARE:
        notes.append(f"The relevance check flagged {dropped} of {len(postings)} postings as other roles; "
                     "that many looks like a misread, so all were kept.")
        relevant = postings
    elif dropped:
        notes.append(f"Dropped {dropped} postings for other roles (relevance check), kept {len(relevant)}.")

    # Seniority: the LLM's answer, or the rules when it had none
    levels = {}
    for p in relevant:
        level = answers.get(p["id"], {}).get("seniority", "unknown")
        if level == "unknown":
            level = seniority_from_text(p.get("title"), f"{p.get('experience_text') or ''} {p.get('description') or ''}")
        levels[p["id"]] = level
    kept = relevant
    wanted = normalise_seniority(extra.get("seniority"))
    if extra.get("seniority") and wanted != "unknown":
        kept, note = _seniority_filter(relevant, levels, wanted)
        notes.append(note)

    # Skills: LLM tech + keyword tech always merged; keyword soft skills only when the LLM gave nothing
    tech_sets, soft_sets, keyword_only = [], [], 0
    for p in kept:
        info = answers.get(p["id"]) or {}
        keyword = p.get("keyword_skills") or extract_skills_keyword(f"{p.get('title')} {p.get('description')}")
        keyword_tech = [k for k in keyword if normalise_skill(k) not in SOFT_SKILLS]
        if info.get("tech_skills") or info.get("soft_skills"):
            tech, soft = split_skills([*info.get("tech_skills", []), *keyword_tech], info.get("soft_skills", []))
        else:
            keyword_only += 1
            tech, soft = split_skills(keyword)
        tech_sets.append(tech)
        soft_sets.append(soft)
    if keyword_only:
        notes.append(f"Skills for {keyword_only} postings came from keyword matching only (the LLM returned none).")

    n = len(kept)
    from_cur = COUNTRY_CURRENCY.get(plan.get("country", "in"), "INR")
    to_cur = (extra.get("currency") or from_cur).upper()
    if to_cur not in FX_TO_INR:
        errors.append(f"No FX rate for {to_cur}, reporting pay in {from_cur}.")
        to_cur = from_cur

    salary = salary_stats(kept, from_cur, to_cur)
    for cur, count in salary["conversions"].items():
        rate = FX_TO_INR[cur] / FX_TO_INR[to_cur]
        notes.append(f"Converted pay for {count} postings from {cur} to {to_cur} at a fixed rate of 1 {cur} = {rate:.4g} {to_cur}.")
    if salary["n_parsed_from_text"]:
        notes.append(f"Pay for {salary['n_parsed_from_text']} postings was parsed from the job description text, not structured fields.")
    if salary["median"] is None and n:
        notes.append(f"No pay range: {salary['reason']}.")

    tech_skills = skill_table(tech_sets, n)
    stats = {
        "role": state.get("role"),
        "location": plan.get("location") or state.get("location"),
        "postings_analysed": n,
        "postings_with_skills": sum(1 for s in tech_sets if s),
        "demand": demand_stats(kept),
        "salary": salary,
        "seniority": dict(Counter(levels[p["id"]] for p in kept).most_common()),
        "relevance": {"checked": len(postings), "dropped_other_roles": len(postings) - len(relevant)},
        "tech_skills": tech_skills,
        "soft_skills": skill_table(soft_sets, n),
        "skills": tech_skills,  # kept for the web UI's skills chart
    }

    trend = history.trend_for(state.get("role"), state.get("location"), n, salary["median"], salary["currency"])
    if trend:
        stats["trend"] = trend
        notes.append(history.trend_note(trend))

    # Analysis wall time: the batches ran in parallel, so their summed ms overstates it
    started = state.get("analysis_started")
    wall = {"nodes": {"analyse_batch": {"wall_ms": round((time.time() - started) * 1000)}}} if started else {}
    batches = state.get("batch_results", [])
    if batches:
        notes.append(f"Analysed {len(batches)} batch(es) in parallel, {sum(not b['ok'] for b in batches)} failed.")
    return {"stats": stats, "postings": kept, "errors": errors, "run_notes": notes, "telemetry": wall}


def _run_notes(state, n, extra_assumptions=()):
    answers = state.get("answers", {})
    return RunNotes(
        questions_asked=list(answers.keys()),
        answers=answers,
        postings_analysed=n,
        assumptions=state.get("run_notes", []) + list(extra_assumptions),
    )


def templates(stats, hint):
    """One plain sentence per part of the brief, built only from stats. Used by the code-built brief and to
    replace a sentence whose numbers aren't in the stats."""
    n = stats.get("postings_analysed", 0)
    demand, salary = stats.get("demand") or {}, stats.get("salary") or {}
    tech = stats.get("tech_skills") or stats.get("skills") or []
    if salary.get("median") is not None:
        pay = (f"Median disclosed pay is {salary['median']:,} {salary['currency']} a year "
               f"(middle half: {salary['p25']:,} - {salary['p75']:,}), from {salary['n_with_pay']} postings.")
    else:
        pay = "Too few postings disclose pay to give a reliable figure."
    return {
        "summary": f"Based on {n} postings for {stats.get('role') or 'this role'} in {stats.get('location') or 'this location'}.",
        "demand": f"{demand.get('count', n)} postings found, {demand.get('posted_last_7d', 0)} of them posted in the last 7 days.",
        "compensation": pay,
        "skills": ("Most requested tech skills: " + ", ".join(f"{s['skill']} ({s['postings']})" for s in tech[:5]) + ".")
        if tech else "No skills could be extracted from these postings.",
        "outlook_reason": hint[1],
    }


def _fallback_brief(state, stats, n, hint, errors):
    """Brief built in code from whatever stats exist, used when the LLM can't write one."""
    role, location = state.get("role", ""), state.get("location", "")
    if not stats:
        summary = f"The analysis for {role} in {location} failed, so no market figures are available."
    elif n == 0:
        summary = f"Not enough postings found for {role} in {location} to describe the market."
    else:
        summary = f"Automatic write-up failed. The figures below come straight from {n} postings for {role} in {location}."

    text = templates(stats, hint) if stats else {}
    demand, salary = stats.get("demand", {}), stats.get("salary", {})
    tech = stats.get("tech_skills") or stats.get("skills") or []
    insights = []
    if demand.get("count"):
        insights.append(Insight(dimension="demand", text=text["demand"],
                                confidence=confidence_for(demand["count"]), postings_count=demand["count"]))
    if salary.get("median") is not None:
        insights.append(Insight(dimension="compensation", text=text["compensation"],
                                confidence=confidence_for(salary["n_with_pay"]), postings_count=salary["n_with_pay"]))
    if tech:
        with_skills = stats.get("postings_with_skills", n)
        insights.append(Insight(dimension="skills", text=text["skills"],
                                confidence=confidence_for(with_skills), postings_count=with_skills))

    titles = state.get("search_plan", {}).get("titles") or [role]
    currency = salary.get("currency") or state.get("extra", {}).get("currency") or "INR"
    brief = MarketBrief(
        summary=summary,
        insights=insights,
        recommendations=Recommendations(
            job_title=titles[0],
            salary_band=SalaryBand(min=None, max=None, currency=currency),
            lead_skills=[s["skill"] for s in tech[:5]],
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
        return [f"finish: could not save preferences: {e}"]
    return []


# ---------- Grounding guardrail ----------

def _band_numbers(brief):
    band = brief["recommendations"]["salary_band"]
    return [{"raw": f"{band[k]:,.0f}", "value": float(band[k]), "half": 0.5, "percent": False}
            for k in ("min", "max") if band.get(k) is not None]


def _brief_texts(brief):
    """Every text in the brief whose numbers must come from the stats."""
    rec = brief["recommendations"]
    return [brief["summary"], brief["outlook_reason"], rec["job_title"], *rec["lead_skills"],
            *(i["text"] for i in brief["insights"])]


def check_brief(brief, ground):
    """(numbers checked, raw text of the ones not found in the stats)."""
    numbers = [n for text in _brief_texts(brief) for n in find_numbers(text)] + _band_numbers(brief)
    return len(numbers), [n["raw"] for n in numbers if not is_grounded(n, ground)]


def fix_with_templates(brief, ground, text, title, top_tech, salary):
    """Replace each sentence that has an unverified number with the template sentence for that part
    (once per field; further bad sentences are dropped). Returns how many sentences were replaced."""
    replaced = 0

    def fix(value, template):
        nonlocal replaced
        out, used = [], False
        for sentence in split_sentences(value):
            if not unverified_numbers(sentence, ground):
                out.append(sentence)
                continue
            replaced += 1
            if not used:
                out.append(template)
                used = True
        return " ".join(out) or template

    brief["summary"] = fix(brief["summary"], text["summary"])
    brief["outlook_reason"] = fix(brief["outlook_reason"], text["outlook_reason"])
    for insight in brief["insights"]:
        insight["text"] = fix(insight["text"], text.get(insight["dimension"], text["summary"]))
    rec = brief["recommendations"]
    if unverified_numbers(rec["job_title"], ground):
        rec["job_title"], replaced = title, replaced + 1
    lead = [s for s in rec["lead_skills"] if not unverified_numbers(s, ground)]
    if len(lead) < len(rec["lead_skills"]):
        rec["lead_skills"], replaced = lead or top_tech, replaced + 1
    if any(not is_grounded(n, ground) for n in _band_numbers(brief)):
        has_pay = salary.get("median") is not None
        rec["salary_band"].update(min=salary.get("p25") if has_pay else None, max=salary.get("p75") if has_pay else None)
        replaced += 1
    return replaced


def grounding_note(grounding):
    note = f"{grounding['grounded']}/{grounding['checked']} numbers verified against computed stats"
    if grounding["fixed"]:
        how = "regenerated once" + (f", then {grounding['templated_sentences']} sentence(s) rebuilt from stats"
                                    if grounding["templated_sentences"] else "")
        note += f"; {grounding['fixed']} unsupported number(s) fixed ({how})"
    return note + "."


# ---------- write_brief ----------

def _tidy(brief, state, stats, hint):
    """Rules applied to every LLM brief: a valid outlook, confidence from posting counts, tech-only lead skills."""
    n = stats.get("postings_analysed", 0)
    if brief.hiring_outlook not in OUTLOOKS or not (brief.outlook_reason or "").strip():
        brief.hiring_outlook, brief.outlook_reason = hint
    for insight in brief.insights:
        insight.postings_count = min(max(insight.postings_count, 0), n)
        insight.confidence = confidence_for(insight.postings_count)
    tech = [s["skill"] for s in (stats.get("tech_skills") or [])[:5]]
    lead = [s for s in brief.recommendations.lead_skills if normalise_skill(s) not in SOFT_SKILLS]
    brief.recommendations.lead_skills = lead or tech
    return brief.model_dump()


def write_brief(state: AgentState):
    stats = state.get("stats") or {}
    n = stats.get("postings_analysed", 0)
    hint = outlook_hint(stats.get("demand", {}), stats.get("salary", {}), n, stats.get("tech_skills"))
    stats_for_llm = {**stats, "outlook_hint": {"label": hint[0], "reason": hint[1]}}
    notes_for_llm = state.get("run_notes", [])
    ground = grounding_values(stats_for_llm, notes_for_llm)
    errors = list(state.get("errors", []))
    new_errors = []

    brief, regenerated, first_bad, replaced = None, False, [], 0
    if n:
        messages = [
            SystemMessage(
                "You write a short job market brief for a hiring manager. Rules:\n"
                "- Use ONLY the numbers in the stats. Never invent figures, companies or skills.\n"
                "- If salary median is null, say pay data is too thin and leave the salary band null.\n"
                "- Give one or more insights for each dimension: demand, compensation, skills. "
                "postings_count is how many postings the insight rests on.\n"
                "- Skills insights and lead_skills use tech_skills; mention soft_skills separately if useful.\n"
                f"- Suggested hiring outlook from simple rules: {hint[0]} ({hint[1]}) "
                "You may disagree, but then explain why in outlook_reason.\n"
                + ("- If there is a trend, mention how postings and pay changed since the previous run.\n" if stats.get("trend") else "")
                + ("- Data is thin (under 30 postings): say so in the summary.\n" if n < 30 else "")
                + DATA_RULE
            ),
            HumanMessage(as_data("stats", {"stats": stats_for_llm, "run_notes": notes_for_llm})),
        ]
        try:
            draft = _tidy(structured(get_llm(), MarketBrief, messages), state, stats, hint)
            _, first_bad = check_brief(draft, ground)
            if first_bad:
                regenerated = True
                retry = messages + [HumanMessage(
                    "Your previous draft used numbers that are not in the stats: " + ", ".join(first_bad)
                    + ". Write the brief again using only numbers that appear in the stats (rounding is fine), "
                    "or no number at all. Previous draft:\n" + json.dumps(draft, default=str)
                )]
                try:
                    second = _tidy(structured(get_llm(), MarketBrief, retry), state, stats, hint)
                    if len(check_brief(second, ground)[1]) <= len(first_bad):
                        draft = second
                except Exception as e:
                    new_errors.append(f"write_brief: regeneration failed: {e}")
                if check_brief(draft, ground)[1]:
                    titles = state.get("search_plan", {}).get("titles") or [state.get("role", "")]
                    top_tech = [s["skill"] for s in (stats.get("tech_skills") or [])[:5]]
                    replaced = fix_with_templates(draft, ground, templates(stats, hint), titles[0], top_tech,
                                                  stats.get("salary") or {})
            brief = draft
        except NoLLM:
            pass  # the brief is built from the stats below; not an error
        except Exception as e:
            new_errors.append(f"write_brief: {e}")

    if brief is None:
        brief = _fallback_brief(state, stats, n, hint, errors + new_errors)
        model_note = "Brief built in code from the stats (no LLM write-up)."
    else:
        model_note = f"Model used: {src.llm.last_model_used}"

    checked, still_bad = check_brief(brief, ground)
    grounding = {
        "checked": checked,
        "grounded": checked - len(still_bad),
        "fixed": len(first_bad),
        "regenerated": regenerated,
        "templated_sentences": replaced,
        "unverified_first_draft": first_bad,
    }
    note = grounding_note(grounding)
    if "Model used" in model_note:
        assumptions = [a for a in brief["run_notes"]["assumptions"] if a not in notes_for_llm]
        brief["run_notes"] = _run_notes(state, n, [*assumptions, model_note, note]).model_dump()
    else:
        brief["run_notes"]["assumptions"].append(note)
    return {"brief": brief, "grounding": grounding, "run_notes": [model_note, note], "errors": new_errors}


def finish(state: AgentState):
    """Attach telemetry and grounding to the brief, remember preferences, and save the run for trends."""
    brief = dict(state.get("brief") or {})
    if not brief:
        return {}
    errors = _save_prefs(state)
    brief["telemetry"] = state.get("telemetry") or {}
    brief["grounding"] = state.get("grounding") or {}
    stats = state.get("stats") or {}
    if stats.get("postings_analysed"):
        history.save_run(state.get("role"), state.get("location"), stats, brief, brief["telemetry"])
    return {"brief": brief, "errors": errors}
