import functools
import json
import uuid
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, StreamingResponse
from langgraph.types import Command
from pydantic import BaseModel

from src.config import DATABASE_URL, REQUIRED_KEYS, get_required
from src.graph import build_graph
from src.report import to_markdown
from src.utils import annual_salary

WEB_DIR = Path(__file__).resolve().parent / "web"
INDEX = WEB_DIR / "index.html"
SAMPLE_POSTINGS = 15

app = FastAPI(title="Talent Market Scout")


@functools.lru_cache(maxsize=1)
def get_graph():
    """One graph per instance, built on first use so a cold start doesn't wait for the database.
    With DATABASE_URL set, paused runs live in Postgres and any instance can resume them;
    without it they live in memory, so run uvicorn with a single worker."""
    return build_graph()


class RunRequest(BaseModel):
    role: str
    location: str
    seniority: str | None = None
    remote: str | bool | None = None
    currency: str | None = None
    approve_plan: bool = False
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
    return {
        "type": "done",
        "brief": values["brief"],
        "markdown": to_markdown(values["brief"], role, location, values.get("errors")),
        "stats": values.get("stats") or {},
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


def _stream(payload, thread_id, user_id):
    """Run the graph and translate its updates into NDJSON events."""
    config = _config(thread_id, user_id)
    # First line straight away, so proxies (and Vercel) start streaming before the graph is built
    yield _line({"type": "start", "thread_id": thread_id})
    try:
        graph = get_graph()
        for key in REQUIRED_KEYS:
            get_required(key)
        for update in graph.stream(payload, config, stream_mode="updates"):
            for node, value in update.items():
                if node == "__interrupt__":
                    pause = value[0].value
                    yield _line({
                        "type": "interrupt",
                        "kind": pause.get("type", "questions"),
                        "thread_id": thread_id,
                        "questions": pause.get("questions", []),
                        "plan": pause.get("plan"),
                    })
                    return
                yield _line({"type": "step", "node": node})

        values = graph.get_state(config).values
        if values.get("brief"):
            yield _line(_done_event(values))
        else:
            message = "; ".join(values.get("errors", [])) or "The run ended without a brief."
            yield _line({"type": "error", "message": message})
    except Exception as e:
        yield _line({"type": "error", "message": str(e) or e.__class__.__name__})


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
    return {"ok": True, "index_found": INDEX.exists(), "db": bool(DATABASE_URL)}


@app.post("/api/run")
def run(req: RunRequest):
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


# Registered last so the /api routes above win. Any other path gets the page, so a refresh never 404s.
@app.get("/{path:path}")
def spa(path: str):
    if path == "api" or path.startswith("api/"):
        return JSONResponse({"detail": "Not Found"}, status_code=404)
    return _index()
