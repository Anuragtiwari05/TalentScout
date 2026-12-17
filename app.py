import functools
import hashlib
import json
import os
import queue
import re
import threading
import time
import traceback
import uuid
from collections import deque
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, StreamingResponse
from langgraph.types import Command
from pydantic import BaseModel, field_validator

from src import history, jd
from src.chat import MAX_QUESTION, answer_question
from src.config import DATABASE_URL, has_key, setup_problem
from src.graph import build_graph
from src.report import to_markdown
from src.utils import annual_salary

WEB_DIR = Path(__file__).resolve().parent / "web"
INDEX = WEB_DIR / "index.html"
SAMPLE_POSTINGS = 15
HEARTBEAT_SECONDS = 8  # send a ping if the graph is quiet this long, so proxies keep the connection open
TIME_BUDGET_SECONDS = 230  # stop between nodes after this, before Vercel's 300s limit cuts the request
# Graph runs in progress in this process: thread_id -> (worker thread, stop flag)
_RUNNING = {}
# New runs per IP per hour; RATE_LIMIT_PER_HOUR=0 turns the limit off (e.g. for local testing)
RUNS_PER_HOUR = int(os.getenv("RATE_LIMIT_PER_HOUR") or 6)
_recent_runs = {}  # ip hash -> deque of start times, when there's no database
_HTML = re.compile(r"[<>]|&#?\w+;|javascript:", re.I)

app = FastAPI(title="Talent Market Scout")


@app.exception_handler(RequestValidationError)
def _friendly_validation_error(request, exc):
    """One readable sentence instead of FastAPI's error list."""
    first = (exc.errors() or [{}])[0]
    message = str(first.get("msg", "Invalid request.")).removeprefix("Value error, ")
    return JSONResponse({"detail": message}, status_code=422)


def _client_ip(request: Request):
    forwarded = request.headers.get("x-forwarded-for")
    return forwarded.split(",")[0].strip() if forwarded else (request.client.host if request.client else "unknown")


def _over_limit_db(key, now):
    """Seconds until the next run is allowed (0 if allowed, and the run is recorded). None if the database fails."""
    try:
        with history.connect() as conn:
            conn.execute("CREATE TABLE IF NOT EXISTS run_limits (ip_hash text NOT NULL, at timestamptz NOT NULL DEFAULT now())")
            conn.execute("DELETE FROM run_limits WHERE at < now() - interval '1 hour'")
            row = conn.execute("SELECT count(*) AS n, extract(epoch FROM min(at)) AS oldest FROM run_limits WHERE ip_hash = %s",
                               (key,)).fetchone()
            if row["n"] >= RUNS_PER_HOUR:
                return max(1, int(row["oldest"] + 3600 - now))
            conn.execute("INSERT INTO run_limits (ip_hash) VALUES (%s)", (key,))
            return 0
    except Exception as e:
        print(f"[rate limit] database unavailable, using memory: {type(e).__name__}", flush=True)
        return None


def _over_limit_memory(key, now):
    times = _recent_runs.setdefault(key, deque())
    while times and times[0] < now - 3600:
        times.popleft()
    if len(times) >= RUNS_PER_HOUR:
        return max(1, int(times[0] + 3600 - now))
    times.append(now)
    return 0


def _rate_limited(request):
    """A 429 response if this IP started RUNS_PER_HOUR runs in the last hour, else None.
    IPs are stored hashed, never as they are."""
    if RUNS_PER_HOUR <= 0:
        return None
    key = hashlib.sha256(_client_ip(request).encode()).hexdigest()[:32]
    now = time.time()
    wait = (_over_limit_db(key, now) if DATABASE_URL else None)
    if wait is None:
        wait = _over_limit_memory(key, now)
    if not wait:
        return None
    minutes = max(1, round(wait / 60))
    return JSONResponse(
        {"detail": f"You've started {RUNS_PER_HOUR} runs in the last hour, the limit for this demo. "
                   f"Please try again in about {minutes} minute{'s' if minutes != 1 else ''}.", "retry_after": wait},
        status_code=429, headers={"Retry-After": str(wait)},
    )


@functools.lru_cache(maxsize=1)
def get_graph():
    """One graph per instance, built on first use so a cold start doesn't wait for the database.
    With DATABASE_URL set, paused runs live in Postgres and any instance can resume them;
    without it they live in memory, so run uvicorn with a single worker."""
    return build_graph()


def _plain_text(value, name, max_len, required=True):
    """Trimmed text without HTML, within length limits; the message is shown to the user."""
    if value is None or isinstance(value, bool):
        return value
    value = " ".join(str(value).split())
    if required and len(value) < 2:
        raise ValueError(f"{name} must be at least 2 characters.")
    if len(value) > max_len:
        raise ValueError(f"{name} must be at most {max_len} characters.")
    if _HTML.search(value):
        raise ValueError(f"{name} can't contain HTML.")
    return value or None


class RunRequest(BaseModel):
    role: str
    location: str
    seniority: str | None = None
    remote: str | bool | None = None
    currency: str | None = None
    approve_plan: bool = False
    user_id: str | None = None

    @field_validator("role", "location")
    @classmethod
    def _request_text(cls, value, info):
        return _plain_text(value, info.field_name.capitalize(), 80)

    @field_validator("seniority", "remote", "currency", "user_id")
    @classmethod
    def _option_text(cls, value, info):
        return _plain_text(value, info.field_name.capitalize(), 64, required=False)


class ChatRequest(BaseModel):
    thread_id: str
    question: str
    user_id: str | None = None

    @field_validator("question")
    @classmethod
    def _question(cls, value):
        return _plain_text(value, "Question", MAX_QUESTION)


class JDRequest(BaseModel):
    thread_id: str
    user_id: str | None = None


class ContinueRequest(BaseModel):
    thread_id: str
    user_id: str | None = None


class ResumeRequest(BaseModel):
    thread_id: str
    user_id: str | None = None
    answers: dict[str, str] | None = None  # reply to clarifying questions
    plan: dict | None = None  # reply to the plan review: the edited plan, or empty to accept it


def _line(obj):
    return json.dumps(obj, default=str) + "\n"


def _salary_text(p):
    values = [v for v in (p.get("salary_min"), p.get("salary_max")) if v]
    if not values:
        # Pay only mentioned in the description
        pay = annual_salary(p)
        return f"~{pay['amount']:,.0f} {pay['currency']} / year" if pay and pay["source"] == "text" else ""
    amount = " - ".join(f"{v:,.0f}" for v in values)
    period = (p.get("salary_period") or "").lower()
    return f"{amount} / {period}" if period else amount


def _done_event(values):
    postings = values.get("postings", [])
    dates = sorted(p["created"][:10] for p in postings if p.get("created"))
    role, location = values.get("role", ""), values.get("location", "")
    telemetry = values.get("telemetry") or {}
    brief = {**values["brief"], "telemetry": telemetry}
    return {
        "type": "done",
        "brief": brief,
        "markdown": to_markdown(brief, role, location, values.get("errors")),
        "stats": values.get("stats") or {},
        "telemetry": telemetry,
        "grounding": values.get("grounding") or {},
        "postings": [
            {
                "title": p.get("title"),
                "company": p.get("company"),
                "location": p.get("location"),
                "url": p.get("url"),
                "salary": _salary_text(p),
            }
            for p in postings[:SAMPLE_POSTINGS]
        ],
        "errors": values.get("errors", []),
        "meta": {
            "role": role,
            "location": location,
            "date_from": dates[0] if dates else None,
            "date_to": dates[-1] if dates else None,
        },
    }


def _config(thread_id, user_id):
    return {"configurable": {"thread_id": thread_id, "user_id": user_id or "default"}}


def _log_failure(thread_id, where, e):
    """Print to stdout so the error shows up in Vercel's logs."""
    print(f"[stream] thread {thread_id} failed {where}: {type(e).__name__}: {e}", flush=True)
    traceback.print_exc()


def _produce(graph, payload, config, out, stop, started):
    """Run the graph (in a worker thread) and put its updates on `out`.

    Stops between nodes when asked to, or when the time budget is used up. Progress is already
    checkpointed at that point, so /api/continue picks up from the last finished node.
    """
    thread_id = config["configurable"]["thread_id"]
    last_node = "start"
    try:
        for update in graph.stream(payload, config, stream_mode="updates"):
            out.put(("update", update))
            last_node = next(iter(update), last_node)
            if stop.is_set():
                return
            if time.monotonic() - started > TIME_BUDGET_SECONDS:
                out.put(("continue", None))
                return
        out.put(("end", None))
    except Exception as e:
        # The checkpoint's `next` is the node that was running when it failed
        try:
            where = "node '" + ", ".join(graph.get_state(config).next) + "'"
        except Exception:
            where = ""
        where = where if where != "node ''" else f"the node after '{last_node}'"
        _log_failure(thread_id, f"in {where}", e)
        out.put(("error", f"{type(e).__name__} in {where}: {e}"))


def _wait_for_previous(thread_id):
    """If a dropped connection left this thread's graph running here, stop it at its next node and wait."""
    previous = _RUNNING.get(thread_id)
    if previous and previous[0].is_alive():
        previous[1].set()
        while previous[0].is_alive():
            previous[0].join(HEARTBEAT_SECONDS)
            yield _line({"type": "ping"})


def _stream(payload, thread_id, user_id):
    """Run the graph and translate its updates into NDJSON events, with pings and a time budget."""
    config = _config(thread_id, user_id)
    started = time.monotonic()
    # First line straight away, so proxies (and Vercel) start streaming before the graph is built
    yield _line({"type": "start", "thread_id": thread_id})
    try:
        graph = get_graph()
        problem = setup_problem()
        if problem:
            raise RuntimeError(problem)
    except Exception as e:
        _log_failure(thread_id, "before starting", e)
        yield _line({"type": "error", "message": str(e) or e.__class__.__name__})
        return

    yield from _wait_for_previous(thread_id)
    updates, stop = queue.Queue(), threading.Event()
    worker = threading.Thread(target=_produce, args=(graph, payload, config, updates, stop, started), daemon=True)
    _RUNNING[thread_id] = (worker, stop)
    worker.start()
    try:
        while True:
            try:
                kind, value = updates.get(timeout=HEARTBEAT_SECONDS)
            except queue.Empty:
                yield _line({"type": "ping"})
                continue

            if kind == "update":
                for node, data in value.items():
                    if node == "__interrupt__":
                        pause = data[0].value
                        yield _line({
                            "type": "interrupt",
                            "kind": pause.get("type", "questions"),
                            "thread_id": thread_id,
                            "questions": pause.get("questions", []),
                            "plan": pause.get("plan"),
                        })
                        return
                    yield _line({"type": "step", "node": node})
            elif kind == "continue":
                yield _line({"type": "continue", "thread_id": thread_id})
                return
            elif kind == "error":
                yield _line({"type": "error", "message": value})
                return
            else:  # end
                values = graph.get_state(config).values
                if values.get("brief"):
                    yield _line(_done_event(values))
                else:
                    message = "; ".join(values.get("errors", [])) or "The run ended without a brief."
                    yield _line({"type": "error", "message": message})
                return
    except Exception as e:
        _log_failure(thread_id, "while streaming", e)
        yield _line({"type": "error", "message": str(e) or e.__class__.__name__})
    finally:
        # Client gone or stream over: let the worker stop at the next node boundary
        stop.set()


def _ndjson(events):
    headers = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
    return StreamingResponse(events, media_type="application/x-ndjson", headers=headers)


def _index():
    if not INDEX.exists():
        # A 404 here would look like a routing problem; this is a bundling one
        return PlainTextResponse("web/index.html not bundled", status_code=500)
    return FileResponse(INDEX)


@app.get("/")
@app.get("/index.html")
def index():
    return _index()


@app.get("/api/health")
def health():
    # Which keys are configured (yes/no only, never the values), so a deploy can be checked from outside
    keys = {"llm": has_key("GROQ_API_KEY"), "jsearch": has_key("RAPIDAPI_KEY"), "jobspipe": has_key("JOBSPIPE_API_KEY")}
    return {"ok": True, "index_found": INDEX.exists(), "db": bool(DATABASE_URL), "keys": keys}


@app.get("/api/history")
def run_history(limit: int = 20):
    """Recent finished runs (role, city, postings, pay, outlook, top skills, telemetry). Empty without a database."""
    return {"db": bool(DATABASE_URL), "runs": history.recent_runs(min(max(limit, 1), 100))}


@app.post("/api/run")
def run(req: RunRequest, request: Request):
    limited = _rate_limited(request)
    if limited:
        return limited
    extra = {"seniority": req.seniority, "remote": req.remote, "currency": req.currency}
    payload = {
        "role": req.role,
        "location": req.location,
        "extra": {k: v for k, v in extra.items() if v},
        "approve_plan": req.approve_plan,
    }
    return _ndjson(_stream(payload, str(uuid.uuid4()), req.user_id))


@app.post("/api/resume")
def resume(req: ResumeRequest):
    if not get_graph().get_state(_config(req.thread_id, req.user_id)).next:
        return _ndjson(iter([_line({"type": "error", "message": "This run has expired. Please start again."})]))
    if req.answers is not None:
        reply = {q: a.strip() or "no preference" for q, a in req.answers.items()}
    else:
        reply = req.plan or "ok"
    return _ndjson(_stream(Command(resume=reply), req.thread_id, req.user_id))


@app.post("/api/continue")
def continue_run(req: ContinueRequest):
    """Pick a run up from its last checkpoint, after a time-budget stop or a dropped connection."""
    config = _config(req.thread_id, req.user_id)
    try:
        state = get_graph().get_state(config)
    except Exception as e:
        _log_failure(req.thread_id, "reading state for continue", e)
        return _ndjson(iter([_line({"type": "error", "message": str(e) or e.__class__.__name__})]))
    if not state.values:
        return _ndjson(iter([_line({"type": "error", "message": "This run has expired. Please start again."})]))
    # None as input means "carry on from the last checkpoint"; a pending pause is asked again
    return _ndjson(_stream(None, req.thread_id, req.user_id))


def _finished_run(thread_id, user_id):
    """The checkpointed state of a finished run, or None."""
    values = get_graph().get_state(_config(thread_id, user_id)).values
    return values if values and values.get("brief") else None


@app.post("/api/chat")
def chat(req: ChatRequest):
    """Answer a follow-up question from this run's postings and stats, as NDJSON: answer, citations, grounding."""
    def events():
        try:
            values = _finished_run(req.thread_id, req.user_id)
            if not values:
                yield _line({"type": "error", "message": "No finished brief for this run. Please run it first."})
                return
            result = answer_question(values, req.question)
        except Exception as e:
            _log_failure(req.thread_id, "in chat", e)
            yield _line({"type": "error", "message": str(e) or e.__class__.__name__})
            return
        yield _line({"type": "answer", "text": result["answer"]})
        yield _line({"type": "citations", "items": result["citations"]})
        yield _line({"type": "grounding", **result["grounding"]})
    return _ndjson(events())


@app.post("/api/jd")
def job_description(req: JDRequest):
    """A job description built from the run's brief and stats, as JSON and Markdown."""
    values = _finished_run(req.thread_id, req.user_id)
    if not values:
        return JSONResponse({"detail": "No finished brief for this run. Please run it first."}, status_code=404)
    result, grounding = jd.build_jd(values)
    return {"jd": result.model_dump(), "markdown": jd.to_markdown(result), "grounding": grounding}


# Registered last so the /api routes above win. Any other path gets the page, so a refresh never 404s.
@app.get("/{path:path}")
def spa(path: str):
    if path == "api" or path.startswith("api/"):
        return JSONResponse({"detail": "Not Found"}, status_code=404)
    asset = _web_file(path)
    if asset:
        return FileResponse(asset, media_type=WEB_TYPES[asset.suffix], headers={"Cache-Control": "no-cache"})
    return _index()


# Set explicitly: on Windows, mimetypes can map .js to text/plain, and browsers refuse that for modules
WEB_TYPES = {".js": "text/javascript", ".css": "text/css", ".html": "text/html", ".json": "application/json",
             ".svg": "image/svg+xml", ".png": "image/png", ".ico": "image/x-icon"}


def _web_file(path):
    """A file inside web/ (styles.css, app.js, globe.js...), or None. Never anything outside web/."""
    if not path:
        return None
    candidate = (WEB_DIR / path).resolve()
    if candidate.suffix not in WEB_TYPES or not candidate.is_file() or WEB_DIR not in candidate.parents:
        return None
    return candidate
