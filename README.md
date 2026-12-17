# Talent Market Scout

An agent that turns a hiring request ("Data Analyst in Bangalore") into an evidence-backed market brief built from live job postings.

[![CI](https://github.com/Anuragtiwari05/TalentScout/actions/workflows/ci.yml/badge.svg)](https://github.com/Anuragtiwari05/TalentScout/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![LangGraph](https://img.shields.io/badge/LangGraph-1.x-1C3C3C)
![LangChain](https://img.shields.io/badge/LangChain-1.x-1C3C3C)
![FastAPI](https://img.shields.io/badge/FastAPI-NDJSON%20stream-009688?logo=fastapi&logoColor=white)
![Groq](https://img.shields.io/badge/Groq-LLMs-F55036)
![Vercel](https://img.shields.io/badge/Vercel-ready-000000?logo=vercel&logoColor=white)
[![Live demo](https://img.shields.io/badge/Live%20demo-talent--scout--5qsz.vercel.app-1F4D3A)](https://talent-scout-5qsz.vercel.app)
[![Video walkthrough](https://img.shields.io/badge/Video-walkthrough-FF0000?logo=youtube&logoColor=white)](https://youtu.be/VwIp_olglS0)

**Live demo:** [talent-scout-5qsz.vercel.app](https://talent-scout-5qsz.vercel.app) · [Video walkthrough](https://youtu.be/VwIp_olglS0) · [Write-up](WRITEUP.md) · [Sample briefs](samples/) · [Deploy guide](DEPLOY.md)

> **Try it.** Open the [live app](https://talent-scout-5qsz.vercel.app). Enter Role `Engineer`, Location `Texas`,
> Currency `USD`, and tick "Review search plan before fetching". Answer the two questions it asks (e.g. software, Austin),
> then approve the plan with "Looks good, fetch postings". A run takes about 1-3 minutes on the free API tiers.

![The brief](docs/screenshots/brief-header.png)
*The brief: hiring outlook, summary and key numbers, all computed from live postings.*

## Features

- Clarifying questions for vague requests, optional plan review, live postings from two sources with automatic broadening.
- Per-posting relevance, seniority and tech/soft skills from one LLM call per batch, run in parallel.
- Demand, pay percentiles, skill shares, seniority mix and trend vs the last run, all computed in Python.
- A brief whose every number is checked against those stats ("12/12 numbers verified").
- **Chat with your brief:** ask follow-up questions; answers come only from the run's postings and stats, cite postings as [P3], and go through the same number check.
- **JD generator:** a job description built from the brief: responsibilities from phrases common in the postings, must-have and nice-to-have skills by share, salary band from the stats.
- Telemetry (time, tokens, cost per node), run history, rate limits and a prompt-injection guard.
- Evals with a CI gate, an MCP server for Claude Desktop, and Docker.

## What's new (redesign: the job market globe)

- The web UI was replaced by a "mission control" page built around a 3D pixel globe (globe.gl). Countries are drawn as
  glowing hexagons. Arcs stream into the searched city while postings are fetched, a ring pulses for every parallel
  batch, and the finished run leaves pins in the outlook colour. See [Design](#design).
- A **mission panel** follows the real graph: read, clarify, plan, fetch (with "widened 1/2"), parallel batches,
  write, verify ("9/9"). It also shows live elapsed time, and LLM calls, tokens and cost when the run ends.
- Both pauses, auto-continue, the chat drawer, the JD modal, history (also shown as pins on the globe), downloads and
  a light printed memo all still work.
- The page is split into `web/index.html`, `web/styles.css`, `web/app.js` and `web/globe.js`, served by `app.py`.
  The API is unchanged.

Screenshots to add (placeholders for now):

- `docs/screenshots/intro.gif`: the globe assembling from hex pixels as the title decodes
- `docs/screenshots/live-graph.gif`: a run, with arcs into the city and the mission panel stepping through the graph
- `docs/screenshots/brief.png`: the brief over the dimmed globe
- `docs/screenshots/chat.png`: the Ask the market drawer with citation chips

## What's new (Phase 2)

- `POST /api/chat` and a CLI follow-up loop: BM25 retrieval (`rank_bm25`) over the run's postings, answers from the fast Groq model.
- `POST /api/jd` and `python main.py ... --jd`: a `JobDescription` (Pydantic) plus Markdown.
- [Evals](#evals): 15 cases, offline by default with deterministic fake LLMs over recorded postings; run in CI on every push.
- [MCP server](#mcp-server-claude-desktop) with `scout_market` and `get_history` tools.
- [Docker](#docker): `Dockerfile` and `docker-compose.yml` (optional local Postgres).
- Safety: at most 6 runs per IP per hour (429 with a friendly message; IPs stored hashed), posting text stripped of
  instruction-like lines and passed to every prompt inside `<postings>` delimiters marked as data, and request validation
  (length limits, no HTML).

## What's new (Phase 1)

- **One LLM call per batch tells us everything about a posting:** is it really this role, what level is it
  (from years of experience and team-lead duties, not just the title), and which tech and soft skills it asks for.
  Postings for other roles are dropped; asking for a seniority keeps that level plus "unknown".
- **Parallel analysis with LangGraph `Send`:** batches run side by side (at most 3 in flight for Groq's limits),
  and job searches for each title run concurrently. The model clients are now built once per process (that alone
  saved ~4s per LLM step).
- **Grounding guardrail:** every number in the brief is checked against the computed stats. A brief with an
  unsupported number is regenerated once; if it still has one, that sentence is rebuilt from the stats.
  Each brief says e.g. "12/12 numbers verified against computed stats".
- **Telemetry:** time, tokens and estimated USD cost per node and per model, plus LLM and job API call counts,
  in the brief JSON, the Markdown and the stream's `done` message.
- **Run history and trends** (with `DATABASE_URL`): each run is saved; the next run for the same role and city
  reports how postings and median pay moved. `GET /api/history?limit=20` lists recent runs.
- **Tests:** `pip install -r requirements-dev.txt && pytest` (no network or keys needed).

See [CHANGELOG.md](CHANGELOG.md) for the decisions behind these.

## The problem

Before opening a role, a hiring manager wants to know: how many companies are hiring for it, what they pay, and
which skills they ask for. Finding out by hand means reading dozens of postings. This agent reads them and writes the summary.

What it does:

- Asks clarifying questions when the request is vague, and lets you review the search plan before it fetches.
- Pulls recent postings from JSearch (Google for Jobs), with JobsPipe as a fallback, and widens the search if results are thin.
- Computes demand, pay percentiles and skill shares in Python, so every number traces back to postings.
- Writes a brief with a hiring outlook, findings with confidence tags, and a recommended title, salary band and lead skills.

## Architecture

```mermaid
flowchart LR
    UI[Browser UI] -->|POST /api/run, /api/resume| API[FastAPI<br/>NDJSON stream]
    CLI[CLI main.py] --> Agent
    API --> Agent[LangGraph agent]
    Agent --> LLM[Groq LLMs<br/>primary + fallback]
    Agent --> Tool[search_jobs tool]
    Tool --> JS[JSearch<br/>primary]
    Tool --> JP[JobsPipe<br/>fallback]
    Agent <--> DB[(Neon Postgres<br/>checkpointer + Store)]
```

```mermaid
flowchart TD
    intake --> check_clarity
    check_clarity -->|unclear| ask_user["ask_user<br/>(interrupt)"]
    ask_user --> check_clarity
    check_clarity -->|clear| plan_search
    plan_search --> approve_plan["approve_plan<br/>(optional interrupt)"]
    approve_plan --> fetch_postings
    fetch_postings -->|"< 30 postings and retries < 2"| broaden
    broaden --> fetch_postings
    fetch_postings -->|enough, or retries used| analyse
    analyse -->|"Send, one per batch"| analyse_batch["analyse_batch x N<br/>(parallel)"]
    analyse_batch --> merge_analysis
    merge_analysis --> write_brief["write_brief<br/>(+ grounding check)"]
    write_brief --> finish
    finish --> brief[(brief: JSON + Markdown)]
```

State (`src/state.py`):

| Field | Type | Purpose |
|---|---|---|
| `role`, `location` | str | The request |
| `extra` | dict | Seniority, work mode, currency (from the request or saved preferences) |
| `questions`, `answers` | list, dict | Clarifying questions and the user's answers |
| `clarify_rounds` | int | Caps clarification at 2 rounds |
| `search_plan` | dict | Titles, location, country, days, pages |
| `approve_plan` | bool | Pause for plan review before fetching |
| `postings` | list[dict] | Cleaned, de-duplicated postings; after analysis, only the relevant ones |
| `retry_count` | int | Broaden retries so far |
| `max_analyse` | int | Cap on postings analysed this run (`--max-analyse`) |
| `analysis_started` | float | When the parallel analysis began, for its wall-clock time |
| `batch_results` | list[dict] | One entry per `analyse_batch` (relevance, seniority, tech and soft skills per posting); `operator.add` reducer |
| `stats` | dict | Demand, salary, `tech_skills`, `soft_skills`, `seniority`, `relevance` and `trend`, computed in Python |
| `brief` | dict | Final brief, validated by Pydantic, with `telemetry` and `grounding` attached |
| `grounding` | dict | `{checked, grounded, fixed, ...}`: numbers in the brief checked against the stats |
| `telemetry` | dict | `{nodes: {name: {ms, tokens_in, tokens_out, cost_usd}}, models, total_ms, total_cost_usd, llm_calls, api_calls}`; merging reducer |
| `errors`, `run_notes` | list[str] | Appended by every node; shown in the brief |

The generated graph is in [docs/graph.md](docs/graph.md).

## Walkthrough

A short video tour of the app on YouTube: [watch the walkthrough](https://youtu.be/VwIp_olglS0).

[![Video walkthrough of Talent Market Scout](https://img.youtube.com/vi/VwIp_olglS0/hqdefault.jpg)](https://youtu.be/VwIp_olglS0)

The screenshots below follow the same run order.

![Request form](docs/screenshots/request-form.png)
*Request form: role, location, seniority, work mode, currency, optional plan review.*

![Clarifying questions](docs/screenshots/pause-questions.png)
*Human-in-the-loop on the live app: for 'Engineer, Texas' the agent pauses and asks which discipline and which city.*

![Plan review](docs/screenshots/plan-review.png)
*Second pause: the plan built from those answers (junior title variants, Austin) can be edited before any API call.*

![Run log](docs/screenshots/run-log.png)
*Live run log streamed from the graph, including broaden retries.*

![Austin brief](docs/screenshots/texas-brief.png)
![Austin findings](docs/screenshots/findings-texas.png)
*Resulting brief: Competitive outlook, pay from 12 of 30 postings shown as a p25-median-p75 strip, skills counted once per posting.*

![Skills](docs/screenshots/skills.png)
*Top skills, counted once per posting with variants merged.*

![Demand](docs/screenshots/demand.png)
*Who is hiring and how recent the postings are.*

![Findings](docs/screenshots/findings.png)
*Every finding carries a confidence tag and the number of postings behind it.*

![Recommendations](docs/screenshots/recommendations.png)
*Suggested title, salary band and lead skills, with sample postings as evidence.*

![Run notes](docs/screenshots/run-notes.png)
*Run notes: sources, duplicates removed, retries, conversions and assumptions.*

## Sample output

**[Data Analyst, Bangalore](samples/clear-data-analyst-bangalore/brief.md)**: a clear request, no questions asked. 58 postings.

> **Competitive.** 31 of 58 postings were posted in the last 7 days, indicating a fast-moving market; however, salary data is unavailable, so the assessment relies mainly on demand signals.
>
> The Bangalore Data Analyst market is active, with over half of the 58 recent postings appearing in the past week. Salary information is scarce, so compensation benchmarks are unavailable. Key skills include SQL, Python, communication, data analysis, and Power BI, which should be highlighted in job ads.
>
> - *Skills (High, 42 postings):* SQL appears in 42 postings (72% share), making it the most ubiquitous technical skill.
> - *Compensation (Low, 2 postings):* Only 2 postings (3% of the sample) disclosed pay, so salary information is too thin to draw reliable conclusions.

**[Engineer, Texas](samples/ambiguous-engineer-texas/brief.md)**: vague, so the agent asked for the discipline and the city (answered: software engineer, Austin). 90 postings.

> **Competitive.** 60 of 90 postings were posted in the last week, showing rapid market activity, so the outlook is Competitive.
>
> Austin's software engineering market is highly active, with 60 of 90 postings appearing in the past week and median pay around $169k. Strong demand exists for communication, Python, and Java skills, so advertise those prominently and offer $135.8k-$200k annually.
>
> - *Compensation (High, 31 postings):* The median annual salary is $169,000, with the middle 50% ranging from $135,800 to $200,000, based on pay data disclosed in 34% of postings.
> - *Skills (High, 41 postings):* Python is required in 46% of postings (41 jobs), making it a core technical skill for candidates.

Each folder has `brief.json`, `brief.md` and `questions.json`.

## Quick start

```bash
git clone https://github.com/Anuragtiwari05/TalentScout.git
cd TalentScout
python -m venv venv
source venv/bin/activate          # Windows: venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env              # then fill it in
```

`.env`:

| Variable | Needed | What for |
|---|---|---|
| `JOBSPIPE_API_KEY` | one job source is needed | JobsPipe postings (the only source when there's no RapidAPI key) |
| `RAPIDAPI_KEY` | optional | JSearch on RapidAPI; when set it's the main source and JobsPipe fills gaps |
| `GROQ_API_KEY` | optional | LLM steps; without it every step uses its rule-based fallback (see below) |
| `DATABASE_URL` | optional | Postgres (Neon) for checkpoints, saved preferences and run history; in memory without it |
| `GOOGLE_API_KEY` | optional | Gemini 2.5 Flash as the last fallback model |
| `GROQ_MODEL`, `GROQ_FAST_MODEL` | optional | Override the two Groq models |

Without `GROQ_API_KEY` the run still finishes: there are no clarifying questions, the search plan uses title
variants and a country guessed from the location, relevance, level and skills come from rules and keywords, and the
brief is written from templates over the computed stats. Chat then returns the best-matching postings, cited, instead
of a written answer. `GET /api/health` shows which keys are set (yes or no, never the values).

CLI:

```bash
python main.py --role "Data Analyst" --location "Bangalore"
python main.py --role "Engineer" --location "Texas" --seniority mid --remote --currency USD \
  --approve-plan --user anurag --out samples/my-run
```

| Flag | Meaning |
|---|---|
| `--role`, `--location` | Required |
| `--seniority` | junior, mid, senior, lead |
| `--remote` | Prefer remote roles |
| `--currency` | INR, USD, GBP (defaults to a saved preference, then the country's currency) |
| `--approve-plan` | Review the search plan before fetching (Enter accepts, or type new titles) |
| `--user` | Whose saved preferences to use (default `default`) |
| `--max-analyse` | Analyse at most this many postings |
| `--out` | Output folder (default `samples/<role>-<location>`) |

After a CLI run you can ask follow-up questions (Enter on an empty line quits; `--no-chat` skips it), and
`--jd` also writes `jd.md` and `jd.json` next to the brief.

Web UI:

```bash
uvicorn app:app --reload        # http://127.0.0.1:8000
```

API:

| Endpoint | What it does |
|---|---|
| `POST /api/run` | Start a run; NDJSON stream of `start`, `step`, `interrupt`, `continue`, `done`, `error`, `ping` |
| `POST /api/resume` | Answer a pause (questions or plan review) |
| `POST /api/continue` | Pick a run up from its last checkpoint |
| `POST /api/chat` | `{thread_id, question}` -> NDJSON `answer`, `citations` (`[{id, title, company, url}]`), `grounding` |
| `POST /api/jd` | `{thread_id}` -> `{jd, markdown, grounding}` |
| `GET /api/history?limit=20` | Recent runs (needs `DATABASE_URL`) |

`/api/run` allows 6 new runs per IP per hour (`RATE_LIMIT_PER_HOUR`, 0 turns it off).

## Evals

`evals/cases.yaml` has 15 cases: a clear request, ambiguous ones (Engineer in Texas, Developer in India), a niche
role with no postings, "idk" answers, junior and senior filters, currency conversion both ways, malformed salary
text, prompt injection inside postings, a simulated jobs API error, and three more clear roles.

```bash
python evals/run_evals.py           # offline: recorded postings + deterministic fake LLMs, no keys (CI runs this)
python evals/run_evals.py --live    # real APIs and models, --max-analyse 15
```

Each case is checked for: no crash, asked when it should, broadened exactly when the rule says so, a valid brief
schema, 100% grounded numbers, an outlook consistent with the rules, and a clean soft/tech split, plus its own
expectations (postings, outlook, currency, seniority levels, notes, errors, chat citations, JD skills). The fake
brief writer always invents one number in its first draft, so every case exercises the grounding guardrail.
Latest offline results ([evals/results.md](evals/results.md)):

Mode: **offline** (cached postings, fake LLMs). Generated 2026-12-18 01:30 by `python evals/run_evals.py`.

**Score: 137/137 checks passed (100%); 15/15 cases fully passing.**

| Case | Checks passed | Notes |
|---|---|---|
| clear-data-analyst-bangalore | 10/10 | grounded 8/8, fixed 1; Favourable (rules: Favourable); fetches [10, 20, 38] |
| ambiguous-engineer-texas | 9/9 | grounded 6/6, fixed 1; Hard to fill (rules: Hard to fill); fetches [10, 10, 10] |
| ambiguous-developer-india | 9/9 | grounded 8/8, fixed 1; Favourable (rules: Favourable); fetches [9, 17, 35] |
| vague-answers-idk | 10/10 | grounded 6/6, fixed 1; Hard to fill (rules: Hard to fill); fetches [10, 10, 10] |
| niche-underwater-welder-shimla | 10/10 | grounded 1/1; Hard to fill (rules: Hard to fill); fetches [0, 0, 0] |
| seniority-junior | 9/9 | grounded 8/8, fixed 1; Favourable (rules: Favourable); fetches [18, 28, 45] |
| seniority-senior | 8/8 | grounded 6/6, fixed 1; Hard to fill (rules: Hard to fill); fetches [10, 20, 37] |
| currency-inr-to-usd | 7/7 | grounded 8/8, fixed 1; Favourable (rules: Favourable); fetches [10, 20, 38] |
| currency-usd-to-inr | 9/9 | grounded 8/8, fixed 1; Favourable (rules: Favourable); fetches [15, 15, 15] |
| malformed-salary-text | 10/10 | grounded 9/9, fixed 1; Favourable (rules: Favourable); fetches [32] |
| prompt-injection-in-postings | 9/9 | grounded 11/11, fixed 1; Competitive (rules: Competitive); fetches [31] |
| api-error | 11/11 | grounded 1/1; Hard to fill (rules: Hard to fill); fetches [0, 0, 0] |
| clear-ai-engineer-mumbai | 9/9 | grounded 8/8, fixed 1; Favourable (rules: Favourable); fetches [9, 18, 37] |
| clear-full-stack-mumbai | 9/9 | grounded 8/8, fixed 1; Favourable (rules: Favourable); fetches [10, 20, 39] |
| clear-backend-austin | 8/8 | grounded 9/9, fixed 1; Hard to fill (rules: Hard to fill); fetches [10, 10, 10] |

## MCP server (Claude Desktop)

`mcp_server.py` exposes the agent over MCP (stdio):

- `scout_market(role, location, seniority?, currency?, answers?)`: returns the brief JSON, or
  `{"status": "needs_clarification", "questions": [...]}` so the client can call again with `answers`.
- `get_history(limit)`: recent runs.

```bash
pip install -r requirements.txt -r requirements-mcp.txt
```

Claude Desktop config (`claude_desktop_config.json`); keys can also come from the project's `.env`:

```json
{
  "mcpServers": {
    "talent-market-scout": {
      "command": "python",
      "args": ["/absolute/path/to/TalentScout/mcp_server.py"],
      "env": { "JOBSPIPE_API_KEY": "your-jobspipe-key" }
    }
  }
}
```

It isn't deployed to Vercel (listed in `.vercelignore`). `MCP_MAX_ANALYSE` (default 40) keeps calls short.

## Docker

```bash
docker compose up --build                 # http://localhost:8000, settings from .env
docker compose --profile db up --build    # plus a local Postgres; set DATABASE_URL=postgresql://scout:scout@db:5432/scout in .env
```

The image is `python:3.12-slim` running uvicorn as a non-root user.

Deploying: see [DEPLOY.md](DEPLOY.md).

## Design

The direction is "mission control for the world's job market": one globe that shows what the agent is doing, with
plain, readable cards for the results.

- **Palette:** deep space `#05070D` with a faint radial glow behind the globe, text `#E9EEF7`, muted `#7C879B`.
  Signal colours each mean one thing: cyan `#4FE3FF` for data and arcs, amber `#FFB547` for pauses, mint `#5CF2A6` for
  success and Favourable, coral `#FF6B5B` for Hard to fill and errors.
- **Glow only on light sources:** layered shadows on live dots, the primary button, the outlook label and the bars,
  plus three.js bloom (UnrealBloomPass) with a threshold that catches pins, arcs and rings but not the dim land.
- **Type:** Space Grotesk for headlines, Inter Tight for body text, and JetBrains Mono for numbers, with tabular figures.
  Cards are rounded (16-20px) with 1px inner borders at 8% white. Backdrop blur is used only on overlays.
- **Globe** (`web/globe.js`): world-atlas 110m countries (decoded from TopoJSON by a 20-line helper, no extra library)
  drawn as hexagons (resolution 3, margin 0.3, cyan at 35%), with a cyan atmosphere, a slow auto-rotate and a starfield.
  On load, the countries drop from scattered heights in longitude bands, then the title decodes in.
- **Every animation means something:**
  - Before a search, arcs between hiring hubs show postings moving.
  - When a run starts, the camera flies to the place.
  - Arcs into the city mean postings arriving; wider arcs mean the search was widened.
  - A mint pulse means a parallel batch finished. Amber means the run is waiting for you.
  - At the end, pins land in the outlook colour.
  - In the brief, numbers count up, the pay band grows from p25 to p75 before the median drops in, and skill bars
    grow in rank order.
- **Fallbacks:** without WebGL, or if the CDN fails, the globe is skipped and everything else still works. Small screens,
  data saver and low-end devices get a lighter globe with no bloom. With reduced motion there is no intro, no
  auto-rotate and no scramble, only simple fades.

## Design decisions

- **Numbers in Python, words from the LLM.** The model never computes a statistic, so it can't invent one. Confidence tags are recomputed from posting counts after the LLM answers.
- **One node, one job.** Each node can fail on its own and record an error, and the run still ends with a brief, built in code if the LLM is down.
- **Two pauses, both optional to answer.** Blank answers become "no preference" and are logged as assumptions; clarification stops after 2 rounds.
- **Postgres checkpointer.** A paused run is stored in Neon, so on serverless any instance can resume it.
- **Two sources, one shape.** JSearch and JobsPipe postings are mapped to the same dict and de-duplicated on normalised title, company and city.
- **Fallback chain for models.** Big Groq model, then the fast one, then Gemini, so a rate limit or malformed answer doesn't end the run.

## Edge cases

| Case | Behaviour |
|---|---|
| Vague role or location | Up to 3 questions, at most 2 rounds, then proceeds with stated assumptions |
| Fewer than 30 postings | Broadens twice: 60 days and 2 pages, then a wider location; JobsPipe added on each retry |
| Zero postings | Brief built in code saying so, outlook "Hard to fill" |
| Pay missing | Parsed from description text; under 3 salaries, no band and the reason is stated |
| Mixed currencies | Converted at fixed rates; each conversion listed in run notes |
| Implausible pay | Values under 50,000 or over 2 crore INR a year are ignored |
| LLM fails or returns bad output | Falls back to the next model, then to keyword skills and a code-built brief |
| Duplicate postings across sources | Removed; the count is in run notes |
| Database unreachable | Warning logged, falls back to in-memory checkpoints and store |

## Status

What the assessment asks for, and where it is:

- [x] LangGraph graph over a typed state (`AgentState` TypedDict, `src/state.py`)
- [x] Human-in-the-loop with `interrupt()` and resume via `Command(resume=...)`
- [x] Checkpointer: Postgres on Neon, in-memory fallback
- [x] Two conditional edges: clarity check (ask or plan) and fetch result (broaden or analyse)
- [x] `@tool` for job search (`search_jobs`), called by the model through tool binding
- [x] Pydantic-validated structured output for every LLM step and the final brief
- [x] Web UI streaming the run (FastAPI + NDJSON)
- [x] Deployed on Vercel: [talent-scout-5qsz.vercel.app](https://talent-scout-5qsz.vercel.app)
- [x] Second pause for plan approval
- [x] Fallback model chain (other Groq model, then Gemini if configured)
- [x] Long-term memory with a LangGraph Store (saved currency and seniority per user)

- [x] Parallel analysis with `Send` fan-out and a merge node
- [x] Grounding check on every number in the brief
- [x] Per-node telemetry (time, tokens, cost) and run history with trends
- [x] Unit tests (`pytest`) and offline evals, both in CI
- [x] Chat with the brief, JD generator, MCP server, Docker, rate limits

Batching for 200+ postings is implemented but not load-tested on the free API quota.

## Project structure

```
.
├── app.py              FastAPI app: NDJSON stream, run/resume/chat/jd/history, rate limit, validation
├── main.py             CLI (run, --jd, follow-up questions)
├── mcp_server.py       MCP server for Claude Desktop
├── src/
│   ├── graph.py        Graph wiring, Postgres checkpointer and store
│   ├── nodes.py        One function per node
│   ├── tools.py        search_jobs tool: JSearch + JobsPipe, cache, dedupe
│   ├── utils.py        Salary parsing, stats, skills, seniority, outlook rules, telemetry, grounding
│   ├── history.py      Run history in Postgres, trends between runs
│   ├── chat.py         Chat with a brief: BM25 retrieval, cited and grounded answers
│   ├── jd.py           Job description generator
│   ├── llm.py          Groq models, fallback chain, structured output
│   ├── schemas.py      Pydantic models for LLM output and the brief
│   ├── state.py        AgentState
│   ├── report.py       Markdown and file output
│   └── config.py       Environment variables
├── web/index.html      Page shell
├── web/styles.css      Styles (mission control look, print memo)
├── web/app.js          Stream client, mission panel, pauses, brief, chat, JD, history
├── web/globe.js        The job market globe (globe.gl, bloom, arcs, rings, pins)
├── tests/              pytest unit tests
├── evals/              Eval cases, runner, fake LLMs, recorded postings, results
├── Dockerfile, docker-compose.yml
├── .github/workflows/  CI: tests + offline evals
├── samples/            Two sample runs
├── docs/               Graph diagram and screenshots
├── WRITEUP.md          Design write-up
├── DEPLOY.md           Vercel and Neon deployment
└── vercel.json
```

## Limitations and what's next

India postings rarely state pay, and what we find is often parsed from text. FX rates are fixed. Relevance is a
keyword filter on titles plus an LLM relevance check. Free API quotas cap how much one run can fetch. Next: live FX rates, salary benchmarks to
fill the pay gap, an eval set for skill extraction, and weekly trend tracking. More in [WRITEUP.md](WRITEUP.md).

---

Built for the Joveo AI Enablement assessment.
