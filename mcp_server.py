"""MCP server for Talent Market Scout: lets Claude Desktop (or any MCP client) run the agent and read run
history. Runs over stdio; not part of the Vercel deployment.

    pip install -r requirements.txt -r requirements-mcp.txt
    python mcp_server.py
"""
import functools
import os
import uuid

from langgraph.types import Command

try:
    from mcp.server.mcpserver import MCPServer as Server  # mcp 2.x renamed FastMCP to MCPServer
except ImportError:
    from mcp.server.fastmcp import FastMCP as Server  # mcp 1.x

from src import history
from src.config import setup_problem
from src.graph import build_graph

# Keep MCP calls short: a client waits for the whole run
MAX_ANALYSE = int(os.getenv("MCP_MAX_ANALYSE") or 40)

server = Server(
    "talent-market-scout",
    instructions="Researches the job market for a role and location from live postings and returns a brief "
                 "(demand, pay, skills, hiring outlook). If the request is vague it returns questions first: "
                 "call scout_market again with the same role and location plus answers.",
)


@functools.lru_cache(maxsize=1)
def _graph():
    return build_graph()


def _run(graph, payload, config):
    """Run until the graph ends or pauses; returns the pause value or None."""
    for update in graph.stream(payload, config, stream_mode="updates"):
        if "__interrupt__" in update:
            return update["__interrupt__"][0].value
    return None


@server.tool()
def scout_market(
    role: str,
    location: str,
    seniority: str | None = None,
    currency: str | None = None,
    answers: dict[str, str] | None = None,
) -> dict:
    """Research the job market for a role in a location and return a market brief as JSON.

    Args:
        role: Job title, e.g. "Data Analyst".
        location: City or region, e.g. "Bangalore".
        seniority: Optional level: intern, junior, mid, senior or lead.
        currency: Optional currency for pay figures: INR, USD, GBP or EUR.
        answers: Answers to clarifying questions from an earlier call, as {question: answer}.

    Returns {"status": "needs_clarification", "questions": [...]} when the request is too vague,
    otherwise {"status": "done", "brief": {...}, "stats": {...}}. Takes 1-3 minutes.
    """
    problem = setup_problem()
    if problem:
        raise RuntimeError(problem)
    graph = _graph()
    config = {"configurable": {"thread_id": str(uuid.uuid4()), "user_id": "mcp"}}
    extra = {k: v for k, v in {"seniority": seniority, "currency": currency}.items() if v}
    payload = {"role": role, "location": location, "extra": extra, "answers": answers or {}, "max_analyse": MAX_ANALYSE}

    pause = _run(graph, payload, config)
    while pause:
        questions = pause.get("questions", [])
        if pause.get("type") == "plan":
            reply = "ok"
        elif not answers:
            return {
                "status": "needs_clarification",
                "questions": questions,
                "next_step": "Call scout_market again with the same role and location and answers={question: answer}.",
            }
        else:
            # Answers were given but the agent still has questions: say "no preference" so it proceeds
            # with stated assumptions instead of asking again
            reply = {q: answers.get(q, "no preference") for q in questions}
        pause = _run(graph, Command(resume=reply), config)

    values = graph.get_state(config).values
    if not values.get("brief"):
        return {"status": "failed", "errors": values.get("errors", [])}
    return {
        "status": "done",
        "brief": {**values["brief"], "telemetry": values.get("telemetry") or {}},
        "stats": values.get("stats") or {},
    }


@server.tool()
def get_history(limit: int = 20) -> dict:
    """Recent finished runs (role, city, postings, median pay, outlook, top skills), newest first.
    Empty when the server has no DATABASE_URL."""
    return {"runs": history.recent_runs(min(max(limit, 1), 100))}


if __name__ == "__main__":
    server.run()
