import atexit
import functools
import logging
import time

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.store.memory import InMemoryStore

from src.config import DATABASE_URL
from src.nodes import (
    analyse,
    approve_plan,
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


def build_graph(checkpointer=None, store=None):
    g = StateGraph(AgentState)
    g.add_node("intake", intake)
    g.add_node("check_clarity", check_clarity)
    g.add_node("ask_user", ask_user)
    g.add_node("plan_search", plan_search)
    g.add_node("approve_plan", approve_plan)
    g.add_node("fetch_postings", fetch_postings)
    g.add_node("broaden", broaden)
    g.add_node("analyse", analyse)
    g.add_node("write_brief", write_brief)

    g.add_edge(START, "intake")
    g.add_edge("intake", "check_clarity")
    g.add_conditional_edges("check_clarity", after_clarity, ["ask_user", "plan_search"])
    g.add_edge("ask_user", "check_clarity")
    g.add_edge("plan_search", "approve_plan")
    g.add_edge("approve_plan", "fetch_postings")
    g.add_conditional_edges("fetch_postings", after_fetch, ["analyse", "broaden"])
    g.add_edge("broaden", "fetch_postings")
    g.add_edge("analyse", "write_brief")
    g.add_edge("write_brief", END)

    saver, memory = get_persistence()
    return g.compile(checkpointer=checkpointer or saver, store=store or memory)
