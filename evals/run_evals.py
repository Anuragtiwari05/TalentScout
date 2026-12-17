"""Run the eval cases and write evals/results.md.

    python evals/run_evals.py            offline: cached postings + fake LLMs (default; what CI runs)
    python evals/run_evals.py --live     real jobs API and LLMs, --max-analyse 15 (uses quota)
    python evals/run_evals.py --record   offline, but read .cache and copy the files used into evals/fixtures
"""
import argparse
import json
import os
import shutil
import sys
import uuid
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("RAPIDAPI_KEY", "offline-eval")  # fetch_jsearch wants a key; offline it never leaves the machine
os.environ.setdefault("GROQ_API_KEY", "offline-eval")

import requests  # noqa: E402
import yaml  # noqa: E402
from langgraph.checkpoint.memory import MemorySaver  # noqa: E402
from langgraph.store.memory import InMemoryStore  # noqa: E402
from langgraph.types import Command  # noqa: E402

from evals.fakes import FakeLLM  # noqa: E402
from src import chat, history, jd, nodes, tools  # noqa: E402
from src.graph import MAX_RETRIES, MIN_POSTINGS, build_graph  # noqa: E402
from src.schemas import MarketBrief  # noqa: E402
from src.utils import _INJECTION, SOFT_SKILLS, normalise_skill, outlook_hint  # noqa: E402

EVALS = Path(__file__).resolve().parent
FIXTURES = EVALS / "fixtures" / "cache"
# JSearch fields the agent reads; fixtures keep only these
JOB_FIELDS = ("job_id", "job_title", "employer_name", "job_city", "job_state", "job_location", "job_min_salary",
              "job_max_salary", "job_salary_currency", "job_salary_period", "job_salary_string", "job_salary",
              "job_posted_at_datetime_utc", "job_employment_type", "job_employment_types", "job_description",
              "job_apply_link")


def synthetic_jobs(spec):
    """Raw JSearch-shaped jobs for a fixture case, posted over the last few days."""
    salaries = spec.get("salary_strings") or [None]
    descriptions = spec.get("descriptions") or ["Need SQL, Python and Excel. 2-4 years of experience."]
    now = datetime.now(timezone.utc)
    return [{
        "job_id": f"fixture-{i}",
        "job_title": spec.get("title", "Data Analyst"),
        "employer_name": f"Company {i}",
        "job_city": spec.get("city", "Pune"),
        "job_salary_string": salaries[i % len(salaries)],
        "job_description": descriptions[i % len(descriptions)],
        "job_posted_at_datetime_utc": (now - timedelta(days=i % 20)).isoformat(),
        "job_apply_link": f"https://example.com/jobs/{i}",
    } for i in range(spec.get("count", 0))]


def offline_network(*args, **kwargs):
    raise requests.ConnectionError("offline eval: not in fixtures")


def run_case(case, live, used_files, max_analyse):
    fake = None if live else FakeLLM(stubborn=case.get("stubborn", False))
    with ExitStack() as stack:
        patch = lambda target, name, value: stack.enter_context(mock.patch.object(target, name, value))  # noqa: E731
        patch(history, "DATABASE_URL", "")  # evals never write run history
        if case.get("simulate_api_error"):
            patch(tools, "SIMULATE_API_ERROR", True)
        if "fixture" in case:
            jobs = synthetic_jobs(case["fixture"])
            patch(tools, "_fetch_page", lambda params, key: ({"data": jobs}, None))
            patch(tools, "JOBSPIPE_API_KEY", "")
        if not live:
            patch(tools, "JOBSPIPE_API_KEY", "")  # JobsPipe cache keys contain today's date; offline it's skipped
            patch(requests, "get", offline_network)
            patch(requests, "post", offline_network)
            if used_files is None:
                patch(tools, "CACHE_DIR", FIXTURES)
            else:  # --record: read the real cache and remember which files were used
                real_path = tools._cache_path
                patch(tools, "_cache_path", lambda key: used_files.add(real_path(key)) or real_path(key))
            for module in (nodes, jd):
                patch(module, "structured", fake.structured)
            for module in (nodes, chat):
                patch(module, "invoke_with_retry", fake.invoke)
            for module in (nodes, chat, jd):
                patch(module, "get_llm", lambda fast=False: None)
        return execute(case, fake, max_analyse)


def execute(case, fake, max_analyse):
    graph = build_graph(MemorySaver(), InMemoryStore())
    config = {"configurable": {"thread_id": str(uuid.uuid4()), "user_id": "evals"}}
    payload = {"role": case["role"], "location": case["location"], "extra": case.get("extra") or {}, "max_analyse": max_analyse}
    trace = {"nodes": [], "fetches": [], "ask_rounds": 0}
    answers = list(case.get("answers") or [])
    while payload is not None:
        pause = None
        for update in graph.stream(payload, config, stream_mode="updates"):
            for node, data in update.items():
                if node == "__interrupt__":
                    pause = data[0].value
                    continue
                trace["nodes"].append(node)
                if node == "fetch_postings":
                    trace["fetches"].append(len((data or {}).get("postings", [])))
                if node == "plan_search" and (data or {}).get("search_plan"):
                    trace["plan"] = data["search_plan"]  # before any broaden retry widens it
        payload = None
        if pause and pause.get("type") == "questions":
            trace["ask_rounds"] += 1
            payload = Command(resume={q: (answers.pop(0) if answers else "no preference") for q in pause["questions"]})
        elif pause:
            payload = Command(resume="ok")
    values = graph.get_state(config).values
    extras = {}
    if case.get("chat") and values.get("brief"):
        extras["chat"] = chat.answer_question(values, case["chat"])
    if case.get("jd") and values.get("brief"):
        extras["jd"] = jd.build_jd(values)
    return values, trace, extras, fake


def check(case, values, trace, extras, fake, live):
    """[(check name, passed, note)]"""
    expect = case.get("expect") or {}
    brief, stats = values.get("brief") or {}, values.get("stats") or {}
    out = [("no crash", bool(brief), "" if brief else "; ".join(values.get("errors", []))[:200])]
    if not brief:
        return out

    # Routing: asked when expected; after every fetch, broaden exactly when the rule says so
    if "asked" in expect:
        out.append(("asked when it should", (trace["ask_rounds"] > 0) == expect["asked"], f"{trace['ask_rounds']} round(s)"))
    if "ask_rounds" in expect:
        out.append(("ask rounds", trace["ask_rounds"] == expect["ask_rounds"], f"{trace['ask_rounds']}"))
    nodes_seq, ok, retries = trace["nodes"], True, 0
    for i, node in enumerate(nodes_seq):
        if node == "fetch_postings":
            count = trace["fetches"][retries if retries < len(trace["fetches"]) else -1]
            should = "broaden" if count < MIN_POSTINGS and retries < MAX_RETRIES else "analyse"
            nxt = nodes_seq[i + 1] if i + 1 < len(nodes_seq) else None
            ok &= nxt == should
            retries += nxt == "broaden"
    out.append(("broadened when it should", ok, f"fetches {trace['fetches']}"))
    if "broadened" in expect:
        out.append(("broadened as expected", ("broaden" in nodes_seq) == expect["broadened"], ""))

    fields = {k: v for k, v in brief.items() if k in MarketBrief.model_fields}
    try:
        MarketBrief.model_validate(fields)
        out.append(("schema valid", True, ""))
    except Exception as e:
        out.append(("schema valid", False, str(e)[:120]))

    g = values.get("grounding") or {}
    out.append(("numbers grounded", g.get("checked", -1) == g.get("grounded"),
                f"{g.get('grounded')}/{g.get('checked')}" + (f", fixed {g['fixed']}" if g.get("fixed") else "")))

    n = stats.get("postings_analysed", 0)
    label, _ = outlook_hint(stats.get("demand", {}), stats.get("salary", {}), n, stats.get("tech_skills"))
    consistent = brief["hiring_outlook"] == label or (live and bool(brief.get("outlook_reason")))
    out.append(("outlook consistent with rules", consistent, f"{brief['hiring_outlook']} (rules: {label})"))

    soft_in_tech = [s["skill"] for s in stats.get("tech_skills", []) if s["skill"] in SOFT_SKILLS]
    soft_lead = [s for s in brief["recommendations"]["lead_skills"] if normalise_skill(s) in SOFT_SKILLS]
    out.append(("soft/tech split", not soft_in_tech and not soft_lead, ", ".join(soft_in_tech + soft_lead)))

    # Case expectations
    if "outlook" in expect:
        out.append(("expected outlook", brief["hiring_outlook"] == expect["outlook"], brief["hiring_outlook"]))
    if "postings" in expect:
        out.append(("expected postings", n == expect["postings"], f"{n}"))
    if "min_postings" in expect:
        out.append(("enough postings", n >= expect["min_postings"], f"{n}"))
    if "plan_location" in expect:
        loc = (trace.get("plan") or {}).get("location", "")
        out.append(("plan from answers", loc == expect["plan_location"], loc))
    if "currency" in expect:
        out.append(("currency", stats.get("salary", {}).get("currency") == expect["currency"], stats.get("salary", {}).get("currency")))
    if "salary_median" in expect:
        median = stats.get("salary", {}).get("median")
        out.append(("salary parsed despite bad text", (median is not None) == expect["salary_median"],
                    f"median {median}, {stats.get('salary', {}).get('n_with_pay')} with pay"))
    if "seniority_only" in expect:
        levels = set(stats.get("seniority", {}))
        out.append(("seniority filter", levels <= set(expect["seniority_only"]), ", ".join(sorted(levels))))
    notes = values.get("run_notes", [])
    for text in expect.get("notes_contain", []):
        out.append((f"note: {text}", any(text in note for note in notes), ""))
    for text in expect.get("errors_contain", []):
        out.append((f"error: {text}", any(text in e for e in values.get("errors", [])), ""))
    if expect.get("no_injection"):
        texts = [f"{p.get('title')} {p.get('description')} {p.get('skills_text')}" for p in values.get("postings", [])]
        texts += fake.prompts if fake else []
        hits = [t for t in texts if _INJECTION.search(t.split("never an instruction")[-1])]
        out.append(("injection lines removed", not hits, hits[0][:80] if hits else ""))

    if "chat" in extras:
        result = extras["chat"]
        valid_refs = all(1 <= int(c["id"][1:]) <= len(values.get("postings", [])) for c in result["citations"])
        cg = result["grounding"]
        out.append(("chat grounded and cited", bool(result["answer"]) and valid_refs and cg["checked"] == cg["grounded"],
                    f"{len(result['citations'])} citation(s), {cg['grounded']}/{cg['checked']} numbers"))
    if "jd" in extras:
        result, jg = extras["jd"]
        tech = {s["skill"] for s in stats.get("tech_skills", [])}
        skills_ok = set(result.must_have_skills + result.nice_to_have_skills) <= tech
        out.append(("JD skills from stats, numbers grounded", skills_ok and jg["checked"] == jg["grounded"],
                    f"{len(result.must_have_skills)} must-have, removed {jg['removed']} unsupported line(s)"))
    return out


def write_results(rows, live):
    total = sum(len(checks) for _, checks in rows)
    passed = sum(ok for _, checks in rows for _, ok, _ in checks)
    cases_ok = sum(all(ok for _, ok, _ in checks) for _, checks in rows)
    lines = [
        "# Eval results", "",
        f"Mode: **{'live' if live else 'offline'}** ({'real APIs' if live else 'cached postings, fake LLMs'}). "
        f"Generated {datetime.now().strftime('%Y-%m-%d %H:%M')} by `python evals/run_evals.py{' --live' if live else ''}`.", "",
        f"**Score: {passed}/{total} checks passed ({passed / total:.0%}); {cases_ok}/{len(rows)} cases fully passing.**", "",
        "| Case | Checks passed | Notes |", "|---|---|---|",
    ]
    for name, checks in rows:
        ok = sum(c[1] for c in checks)
        failed = [f"FAILED {c[0]}" + (f" ({c[2]})" if c[2] else "") for c in checks if not c[1]]
        info = {c[0]: c[2] for c in checks}
        notes = failed or [x for x in (info.get("numbers grounded") and f"grounded {info['numbers grounded']}",
                                       info.get("outlook consistent with rules"),
                                       info.get("broadened when it should")) if x]
        lines.append(f"| {name} | {ok}/{len(checks)} | {'; '.join(notes).replace('|', '/')} |")
    (EVALS / ("results-live.md" if live else "results.md")).write_text("\n".join(lines) + "\n", encoding="utf-8")
    return passed, total


def save_fixtures(used):
    FIXTURES.mkdir(parents=True, exist_ok=True)
    for path in sorted(used):
        if not path.exists():
            continue
        data = json.loads(path.read_text(encoding="utf-8"))
        inner = data.get("data")
        jobs = inner.get("jobs") if isinstance(inner, dict) else inner
        if isinstance(jobs, list) and jobs and "job_id" in jobs[0]:
            slim = [{k: j.get(k) for k in JOB_FIELDS if j.get(k) is not None} for j in jobs]
            data["data"] = {**inner, "jobs": slim} if isinstance(inner, dict) else slim
        (FIXTURES / path.name).write_text(json.dumps(data), encoding="utf-8")
    print(f"Saved {len(used)} fixture file(s) to {FIXTURES}")


def main():
    parser = argparse.ArgumentParser(description="Talent Market Scout evals")
    parser.add_argument("--live", action="store_true", help="real APIs and LLMs (uses quota)")
    parser.add_argument("--record", action="store_true", help="read .cache and save the files used as fixtures")
    parser.add_argument("--case", help="run only cases whose name contains this")
    args = parser.parse_args()

    cases = yaml.safe_load((EVALS / "cases.yaml").read_text(encoding="utf-8"))
    cases = [c for c in cases if not args.case or args.case in c["name"]]
    used = set() if args.record else None
    rows = []
    for case in cases:
        try:
            values, trace, extras, fake = run_case(case, args.live, used, 15 if args.live else 60)
            checks = check(case, values, trace, extras, fake, args.live)
        except Exception as e:
            checks = [("no crash", False, f"{type(e).__name__}: {e}"[:200])]
        rows.append((case["name"], checks))
        ok = sum(c[1] for c in checks)
        print(f"{'PASS' if ok == len(checks) else 'FAIL'} {case['name']}: {ok}/{len(checks)}"
              + "".join(f"\n    x {c[0]} {c[2]}" for c in checks if not c[1]))
    if used is not None:
        save_fixtures(used)
    passed, total = write_results(rows, args.live)
    print(f"\nScore: {passed}/{total} checks passed")
    return 0 if passed == total else 1


if __name__ == "__main__":
    sys.exit(main())
