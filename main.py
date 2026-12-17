import argparse
import json
import re
import uuid
from pathlib import Path

from langgraph.types import Command

from src import jd
from src.chat import answer_question
from src.config import setup_problem
from src.graph import build_graph
from src.report import save_run
from src.utils import telemetry_line


def slugify(text):
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def run(graph, payload, config):
    """Stream the graph, print each node as it finishes, and return the pause (or None)."""
    pause = None
    for update in graph.stream(payload, config, stream_mode="updates"):
        for node in update:
            if node == "__interrupt__":
                pause = update[node][0].value
            else:
                print(f"-> {node}")
    return pause


def ask_questions(questions):
    print("\nA few questions first (press Enter to skip):")
    answers = {}
    for n, q in enumerate(questions, 1):
        answers[q] = input(f"{n}. {q}\n   > ").strip() or "no preference"
    print()
    return answers


def review_plan(plan):
    print("\nSearch plan:")
    print(f"  Titles:   {', '.join(plan['titles'])}")
    print(f"  Location: {plan['location']} ({plan['country'].upper()})")
    print(f"  Days:     last {plan['max_days_old']}")
    reply = input("Press Enter to accept, or type comma-separated titles:\n   > ").strip()
    print()
    titles = [t.strip() for t in reply.split(",") if t.strip()]
    return {"titles": titles} if titles else "ok"


def save_jd(values, out_dir):
    result, grounding = jd.build_jd(values)
    out = Path(out_dir)
    (out / "jd.md").write_text(jd.to_markdown(result), encoding="utf-8")
    (out / "jd.json").write_text(json.dumps({"jd": result.model_dump(), "grounding": grounding}, indent=2), encoding="utf-8")
    print(f"Job description: {out / 'jd.md'} ({grounding['grounded']}/{grounding['checked']} numbers verified)")


def chat_loop(values):
    """Follow-up questions about the brief until the user presses Enter on an empty line."""
    while True:
        try:
            question = input("\nAsk a follow-up (Enter to quit): ").strip()
        except EOFError:
            return
        if not question:
            return
        result = answer_question(values, question)
        print(f"\n{result['answer']}")
        for c in result["citations"]:
            print(f"  [{c['id']}] {c['title']} - {c['company']}" + (f" ({c['url']})" if c.get("url") else ""))
        g = result["grounding"]
        print(f"  Grounding: {g['grounded']}/{g['checked']} numbers verified")


def main():
    parser = argparse.ArgumentParser(description="Talent Market Scout")
    parser.add_argument("--role", required=True)
    parser.add_argument("--location", required=True)
    parser.add_argument("--seniority")
    parser.add_argument("--remote", action="store_true")
    parser.add_argument("--currency")
    parser.add_argument("--out")
    parser.add_argument("--approve-plan", action="store_true", help="review the search plan before fetching")
    parser.add_argument("--user", default="default", help="whose saved preferences to use")
    parser.add_argument("--max-analyse", type=int, help="analyse at most this many postings")
    parser.add_argument("--jd", action="store_true", help="also write a job description (jd.md) from the brief")
    parser.add_argument("--no-chat", action="store_true", help="skip the follow-up questions at the end")
    args = parser.parse_args()

    problem = setup_problem()
    if problem:
        raise SystemExit(problem)

    extra = {"seniority": args.seniority, "remote": args.remote or None, "currency": args.currency}
    extra = {k: v for k, v in extra.items() if v}
    out_dir = args.out or f"samples/{slugify(args.role + '-' + args.location)}"

    graph = build_graph()
    config = {"configurable": {"thread_id": str(uuid.uuid4()), "user_id": args.user}}

    payload = {"role": args.role, "location": args.location, "extra": extra, "approve_plan": args.approve_plan}
    if args.max_analyse:
        payload["max_analyse"] = args.max_analyse
    pause = run(graph, payload, config)
    while pause:
        reply = review_plan(pause["plan"]) if pause.get("type") == "plan" else ask_questions(pause["questions"])
        pause = run(graph, Command(resume=reply), config)

    final = graph.get_state(config).values
    if not final.get("brief"):
        print("\nNo brief was produced.")
        for e in final.get("errors", []):
            print(f"- {e}")
        return

    # The state's telemetry includes the last node, which the copy inside the brief can't
    brief = {**final["brief"], "telemetry": final.get("telemetry") or {}}
    path = save_run(brief, final, out_dir)
    grounding = final.get("grounding") or {}
    print(f"\n{brief['summary']}")
    print(f"\nOutlook: {brief['hiring_outlook']} - {brief['outlook_reason']}")
    print(f"\n{telemetry_line(brief['telemetry'])}")
    if grounding:
        print(f"Grounding: {grounding['grounded']}/{grounding['checked']} numbers verified against computed stats"
              f" ({grounding['fixed']} fixed)")
    print(f"\nSaved to {path}")
    if args.jd:
        save_jd(final, out_dir)
    if not args.no_chat:
        chat_loop(final)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nStopped.")
    except RuntimeError as e:
        if str(e).startswith("Missing"):
            print(f"Config error: {e}")
        else:
            raise
