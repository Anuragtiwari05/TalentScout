import argparse
import re
import uuid

from langgraph.types import Command

from src.config import get_required
from src.graph import build_graph
from src.report import save_run


def slugify(text):
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def run(graph, payload, config):
    """Stream the graph, print each node as it finishes, and return any pending questions."""
    questions = []
    for update in graph.stream(payload, config, stream_mode="updates"):
        for node in update:
            if node == "__interrupt__":
                questions = update[node][0].value["questions"]
            else:
                print(f"-> {node}")
    return questions


def main():
    parser = argparse.ArgumentParser(description="Talent Market Scout")
    parser.add_argument("--role", required=True)
    parser.add_argument("--location", required=True)
    parser.add_argument("--seniority")
    parser.add_argument("--remote", action="store_true")
    parser.add_argument("--currency")
    parser.add_argument("--out")
    args = parser.parse_args()

    for key in ("GROQ_API_KEY", "ADZUNA_APP_ID", "ADZUNA_APP_KEY"):
        get_required(key)

    extra = {"seniority": args.seniority, "remote": args.remote or None, "currency": args.currency}
    extra = {k: v for k, v in extra.items() if v}
    out_dir = args.out or f"samples/{slugify(args.role + '-' + args.location)}"

    graph = build_graph()
    config = {"configurable": {"thread_id": str(uuid.uuid4())}}

    questions = run(graph, {"role": args.role, "location": args.location, "extra": extra}, config)
    while questions:
        print("\nA few questions first (press Enter to skip):")
        answers = {}
        for n, q in enumerate(questions, 1):
            answers[q] = input(f"{n}. {q}\n   > ").strip() or "no preference"
        print()
        questions = run(graph, Command(resume=answers), config)

    final = graph.get_state(config).values
    if not final.get("brief"):
        print("\nNo brief was produced.")
        for e in final.get("errors", []):
            print(f"- {e}")
        return

    brief = final["brief"]
    path = save_run(brief, final, out_dir)
    print(f"\n{brief['summary']}")
    print(f"\nOutlook: {brief['hiring_outlook']} - {brief['outlook_reason']}")
    print(f"\nSaved to {path}")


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
