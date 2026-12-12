from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph

from src.nodes import (
    analyse,
    ask_user,
    broaden,
    check_clarity,
    fetch_postings,
    intake,
    plan_search,
    write_brief,
)
from src.state import AgentState

MIN_POSTINGS = 30
MAX_RETRIES = 2


def after_clarity(state: AgentState):
    return "ask_user" if state.get("needs_clarification") else "plan_search"


def after_fetch(state: AgentState):
    enough = len(state.get("postings", [])) >= MIN_POSTINGS
    out_of_retries = state.get("retry_count", 0) >= MAX_RETRIES
    return "analyse" if enough or out_of_retries else "broaden"


def build_graph(checkpointer=None):
    g = StateGraph(AgentState)
    g.add_node("intake", intake)
    g.add_node("check_clarity", check_clarity)
    g.add_node("ask_user", ask_user)
    g.add_node("plan_search", plan_search)
    g.add_node("fetch_postings", fetch_postings)
    g.add_node("broaden", broaden)
    g.add_node("analyse", analyse)
    g.add_node("write_brief", write_brief)

    g.add_edge(START, "intake")
    g.add_edge("intake", "check_clarity")
    g.add_conditional_edges("check_clarity", after_clarity, ["ask_user", "plan_search"])
    g.add_edge("ask_user", "check_clarity")
    g.add_edge("plan_search", "fetch_postings")
    g.add_conditional_edges("fetch_postings", after_fetch, ["analyse", "broaden"])
    g.add_edge("broaden", "fetch_postings")
    g.add_edge("analyse", "write_brief")
    g.add_edge("write_brief", END)

    return g.compile(checkpointer=checkpointer or MemorySaver())
