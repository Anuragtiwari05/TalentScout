# Talent Market Scout

A command-line agent that takes a hiring request (a role and a location) and writes a short job market brief for it.
If the request is vague, it stops and asks you a few questions first. It then pulls live job postings from the Adzuna API and works out demand, pay and the most requested skills in plain Python.
An LLM turns those numbers into a brief, which is saved as Markdown and JSON.

## Graph

Full diagram and routing notes: [docs/graph.md](docs/graph.md)

```mermaid
---
config:
  flowchart:
    curve: linear
---
graph TD;
	__start__([<p>__start__</p>]):::first
	intake(intake)
	check_clarity(check_clarity)
	ask_user(ask_user)
	plan_search(plan_search)
	fetch_postings(fetch_postings)
	broaden(broaden)
	analyse(analyse)
	write_brief(write_brief)
	__end__([<p>__end__</p>]):::last
	__start__ --> intake;
	analyse --> write_brief;
	ask_user --> check_clarity;
	broaden --> fetch_postings;
	check_clarity -.-> ask_user;
	check_clarity -.-> plan_search;
	fetch_postings -.-> analyse;
	fetch_postings -.-> broaden;
	intake --> check_clarity;
	plan_search --> fetch_postings;
	write_brief --> __end__;
	classDef default fill:#f2f0ff,line-height:1.2
	classDef first fill-opacity:0
	classDef last fill:#bfb6fc
```

## Tech

- **LangGraph**: the state graph, `interrupt()` for the clarifying questions, and a checkpointer (`MemorySaver`) so a paused run can be resumed.
- **LangChain**: the `@tool` wrapper around the Adzuna search, `bind_tools`, and `with_structured_output`.
- **Groq**, with two models:
  - `GROQ_MODEL` (default `llama-3.3-70b-versatile`) checks clarity, plans the search and writes the brief.
  - `GROQ_FAST_MODEL` (default `llama-3.1-8b-instant`) extracts skills from postings in batches of 20.
- **Adzuna API**: live job postings for India, the US and the UK.
- **Pydantic v2**: schemas for every LLM output (`src/schemas.py`).

## Setup

```bash
git clone https://github.com/Anuragtiwari05/TalentScout.git
cd TalentScout
python -m venv venv
venv\Scripts\activate          # Windows
# source venv/bin/activate     # macOS / Linux
pip install -r requirements.txt
cp .env.example .env
```

Fill in `.env`:

| Key | Where to get it |
|---|---|
| `GROQ_API_KEY` | https://console.groq.com/keys |
| `ADZUNA_APP_ID`, `ADZUNA_APP_KEY` | Register an app at https://developer.adzuna.com |
| `GROQ_MODEL`, `GROQ_FAST_MODEL` | Optional; the defaults above are used if left empty |
| `DATABASE_URL` | Optional Neon Postgres URL from https://neon.tech. Not used by the code yet. |

## Usage

```bash
python main.py --role "data analyst" --location "Bangalore" \
  [--seniority senior] [--remote] [--currency USD] [--out samples/my-run]
```

| Flag | Meaning |
|---|---|
| `--role` | Role to hire for (required) |
| `--location` | City or region (required) |
| `--seniority` | Optional, e.g. `junior`, `senior` |
| `--remote` | Optional flag, marks the role as remote |
| `--currency` | Report pay in `INR`, `USD` or `GBP` (default: currency of the searched country) |
| `--out` | Output folder (default: `samples/<role>-<location>`) |

If the request is vague, the run pauses and asks you up to 3 questions. Press Enter to skip a question; your answer is then recorded as "no preference". For example (the questions come from the LLM, so yours will differ):

```
$ python main.py --role "engineer" --location "Texas"
-> intake
-> check_clarity

A few questions first (press Enter to skip):
1. What type of engineer are you hiring (e.g. software, civil, mechanical)?
   > backend software engineer
2. Which city in Texas should the search focus on?
   >

-> ask_user
-> check_clarity
-> plan_search
-> fetch_postings
-> analyse
-> write_brief

<summary>

Outlook: Competitive - <reason>

Saved to samples\engineer-texas
```

Each run writes three files to the output folder:
- `brief.md`: the readable brief.
- `brief.json`: the same brief in `MarketBrief` form.
- `questions.json`: the questions asked and your answers.

## Project structure

```
main.py            CLI: parses flags, streams the graph, asks questions on interrupt, saves output
src/config.py      Loads .env; get_required() fails with a clear message if a key is missing
src/state.py       AgentState TypedDict shared by all nodes
src/schemas.py     Pydantic models for LLM output: ClarityCheck, SearchPlan, SkillBatch, MarketBrief
src/tools.py       search_jobs @tool for Adzuna (retries, file cache, cleaned postings) and dedupe()
src/llm.py         Groq client factory, structured() with retries, invoke_with_retry() for rate limits
src/utils.py       Pure-Python stats: salary, demand, skill counts, confidence, outlook hint, safe_node
src/nodes.py       One function per graph node
src/graph.py       Builds and compiles the StateGraph with its two routing functions
src/report.py      Turns a brief into Markdown and writes brief.json, brief.md, questions.json
docs/graph.md      Mermaid diagram of the graph
samples/           Saved example runs
```

## State

`AgentState` (`src/state.py`) is a `TypedDict` with `total=False`. `errors` and `run_notes` use `operator.add`, so each node can add to them without overwriting what is already there.

| Field | Holds |
|---|---|
| `role` | Role being hired for, as typed by the user |
| `location` | City or region, as typed by the user |
| `extra` | Optional details from the CLI: `seniority`, `remote`, `currency` |
| `needs_clarification` | Set by `check_clarity`; decides whether to go to `ask_user` |
| `questions` | Questions waiting for the user (up to 3) |
| `answers` | All answers so far, keyed by question |
| `clarify_rounds` | Number of question rounds asked; capped at 2 |
| `search_plan` | Title variants, location, Adzuna country code, `max_days_old`, `target_count`, `pages` |
| `postings` | Cleaned, de-duplicated, relevance-filtered postings |
| `retry_count` | Number of times `broaden` has loosened the search |
| `errors` | Error messages from any node (appended) |
| `stats` | Demand, salary and top-skill numbers computed in Python |
| `brief` | Final `MarketBrief` as a dict |
| `run_notes` | Log of what happened (questions, retries, conversions); becomes the brief's assumptions |

## How it handles edge cases

- **Large volume.**
  - Each title fetches at most 2 pages of 50 postings.
  - Results are de-duplicated by id and by title + company + location.
  - At most 300 postings are analysed, with skills sent to the fast model in batches of 20.
- **Few postings.**
  - Under 30 postings, `broaden` retries up to twice: first it looks back 60 days, fetches 2 pages and adds a title without seniority words; then it drops the city from the location.
  - After that the graph analyses what it has. Insight confidence is set in code from the posting count, and under 30 postings the brief says the data is thin.
  - With zero postings, the brief is built in code without calling the LLM.
- **Vague answers.**
  - Questions stop after 2 rounds.
  - "no preference", "idk" and "any" count as answered: the LLM picks a default and it is recorded as an assumption.
  - An empty answer is stored as "no preference".
- **Salary data.**
  - Adzuna's predicted salaries are ignored. Each posting's pay is the midpoint of its min and max, and values under 200 are treated as hourly (x2080).
  - The median and range are only reported if at least 3 postings disclose pay; otherwise the salary band is left empty.
  - If pay is converted to another currency, the rate used is written to the run notes.
- **API errors.**
  - Adzuna:
    - Timeouts, 429s and 5xx errors are retried after 1s, 2s and 4s; 400 and 401 errors are not retried.
    - Each results page is cached in `.cache/`.
    - The tool never raises; it returns an `error` field.
  - Groq: rate limits wait 5s and retry, and bad structured output is retried.
  - `plan_search`, `fetch_postings` and `analyse` are wrapped in `safe_node`, so a crash becomes an entry in `errors`. If the LLM can't write the brief, a fallback brief is built from the stats, so every run ends with a brief.

## Known limitations

- Adzuna returns truncated descriptions, and only the first 600 characters are kept, so skill counts are approximate and miss skills listed further down a posting.
- Postings where Adzuna predicted the salary are excluded, so pay statistics often rest on a small share of postings.
- Currency conversion uses fixed rates (1 USD = 83 INR, 1 GBP = 105 INR), not live ones.
- `MemorySaver` keeps checkpoints in memory, so a paused run can only be resumed in the same process. Closing the terminal mid-question loses the run.
- Groq free-tier rate limits slow down large runs: 300 postings means 15 skill-extraction calls, and each 429 adds a 5-second wait.
- The relevance filter is keyword-based. It drops postings whose title shares no word with a planned title, so it can keep loosely related titles that share a generic word like "analyst" and drop relevant ones with unusual titles.
- Currency defaults only cover the three Adzuna countries the planner is told to use (`in`, `us`, `gb`).

## Samples

Example runs are saved in [samples/](samples/), one folder per run (`samples/<role>-<location>/`), each with `brief.md`, `brief.json` and `questions.json`.
