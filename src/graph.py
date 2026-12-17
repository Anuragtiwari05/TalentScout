import atexit
import functools
import logging
import time

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.store.memory import InMemoryStore
from langgraph.types import Send

from src.config import DATABASE_URL
from src.nodes import (
    analyse,
    analyse_batch,
    approve_plan,
    ask_user,
    batch_payloads,
    broaden,
    check_clarity,
    fetch_postings,
    finish,
    intake,
    merge_analysis,
    plan_search,
    write_brief,
)
from src.state import AgentState
from src.utils import track_node

MIN_POSTINGS = 30
MAX_RETRIES = 2


def after_clarity(state: AgentState):
    return "ask_user" if state.get("needs_clarification") else "plan_search"


def after_fetch(state: AgentState):
    enough = len(state.get("postings", [])) >= MIN_POSTINGS
    out_of_retries = state.get("retry_count", 0) >= MAX_RETRIES
    return "analyse" if enough or out_of_retries else "broaden"


def fan_out(state: AgentState):
    """One analyse_batch per batch of postings, run in parallel; straight to merge when there are none."""
    payloads = batch_payloads(state)
    return [Send("analyse_batch", p) for p in payloads] if payloads else "merge_analysis"


log = logging.getLogger(__name__)


def _setup_once(*backends):
    """Create the tables. Safe to repeat, but two cold starts at the same moment can race
    on the migrations table, so if it fails we wait for the other instance and try once more."""
    for attempt in range(2):
        try:
            for backend in backends:
                backend.setup()
            return
        except Exception:
            if attempt:
                raise
            time.sleep(2)


def _postgres():
    from langgraph.checkpoint.postgres import PostgresSaver
    from langgraph.store.postgres import PostgresStore
    from psycopg.rows import dict_row
    from psycopg_pool import ConnectionPool

    # prepare_threshold=0: Neon's pooler (PgBouncer) can't keep prepared statements between queries
    pool = ConnectionPool(
        DATABASE_URL,
        min_size=1,
        max_size=5,
        open=False,
        check=ConnectionPool.check_connection,  # Neon drops idle connections; replace them quietly
        kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row},
    )
    try:
        pool.open(wait=True, timeout=15)
        saver, store = PostgresSaver(pool), PostgresStore(pool)
        _setup_once(saver, store)
    except Exception:
        pool.close()
        raise
    atexit.register(pool.close)  # otherwise the CLI waits on the pool's threads before exiting
    return saver, store


@functools.lru_cache(maxsize=1)
def get_persistence():
    """(checkpointer, store), built once per process: Postgres when DATABASE_URL is set, else in memory."""
    if DATABASE_URL:
        try:
            return _postgres()
        except Exception as e:
            log.warning("Postgres unavailable (%s: %s). Using in-memory checkpoints and store, "
                        "so paused runs and saved preferences only last until restart.", type(e).__name__, e)
    return MemorySaver(), InMemoryStore()


NODES = {
    "intake": intake,
    "check_clarity": check_clarity,
    "ask_user": ask_user,
    "plan_search": plan_search,
    "approve_plan": approve_plan,
    "fetch_postings": fetch_postings,
    "broaden": broaden,
    "analyse": analyse,
    "analyse_batch": analyse_batch,
    "merge_analysis": merge_analysis,
    "write_brief": write_brief,
    "finish": finish,
}


def build_graph(checkpointer=None, store=None):
    g = StateGraph(AgentState)
    for name, node in NODES.items():
        g.add_node(name, track_node(name)(node))  # every node is timed and its LLM/API usage counted

    g.add_edge(START, "intake")
    g.add_edge("intake", "check_clarity")
    g.add_conditional_edges("check_clarity", after_clarity, ["ask_user", "plan_search"])
    g.add_edge("ask_user", "check_clarity")
    g.add_edge("plan_search", "approve_plan")
    g.add_edge("approve_plan", "fetch_postings")
    g.add_conditional_edges("fetch_postings", after_fetch, ["analyse", "broaden"])
    g.add_edge("broaden", "fetch_postings")
    g.add_conditional_edges("analyse", fan_out, ["analyse_batch", "merge_analysis"])
    g.add_edge("analyse_batch", "merge_analysis")
    g.add_edge("merge_analysis", "write_brief")
    g.add_edge("write_brief", "finish")
    g.add_edge("finish", END)

    if checkpointer is None or store is None:
        saver, memory = get_persistence()
        checkpointer, store = checkpointer or saver, store or memory
    return g.compile(checkpointer=checkpointer, store=store)
