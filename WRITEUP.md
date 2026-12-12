# Talent Market Scout: write-up

## Architecture

The agent is a LangGraph `StateGraph` with eight nodes: `intake`, `check_clarity`, `ask_user`, `plan_search`, `fetch_postings`, `broaden`, `analyse` and `write_brief`. Two routing functions decide whether to ask the user questions and whether there are enough postings yet (see `docs/graph.md`). All nodes share one `AgentState` TypedDict. `errors` and `run_notes` are append-only lists (`operator.add`), so any node can log to them without overwriting another node's entries.

Each node does one job, either with the LLM or without it. That keeps each LLM call small, with one Pydantic schema, and makes the loops (questions, search retries) simple edges rather than logic hidden inside a node. `safe_node` turns a node crash into an error entry instead of killing the run.

All statistics are computed in Python (`src/utils.py`), not by the LLM: posting counts, how recent postings are, salary median and quartiles, top employers and skill counts. The LLM only writes the text around those numbers and is told to use nothing else. Insight confidence is then reset in code from posting counts. So every figure in the brief comes from a specific set of postings.

Two Groq models are used. The 70B model handles judgement: clarity, search titles, the brief. The 8B model extracts skills from up to 300 postings in batches of 20. That is the most frequent and simplest call, so the faster model keeps runs quick and uses less of the rate limit.

## Human-in-the-loop

`ask_user` calls `interrupt({"questions": [...]})`. The checkpointer saves the state, and `main.py` turns the `__interrupt__` update into terminal prompts. The answers go back through `graph.stream(Command(resume={question: answer}), config)` with the same `thread_id`. The checkpointer finds that thread's saved state and re-runs `ask_user`, and this time `interrupt()` returns the answers. Nothing in `ask_user` runs before the interrupt, so re-running it is safe.

There are at most two rounds of questions. After that, `check_clarity` moves on and records that it proceeded with assumptions. Answers like "no preference", "idk" or "any", and empty input, count as answered. The LLM picks a sensible default, its reason goes into `run_notes`, and it ends up in the brief's assumptions.

## Failure modes

- Adzuna descriptions are truncated, and only the first 600 characters are kept, so skill counts miss anything listed further down.
- The relevance filter matches words in job titles. It keeps a "Business Analyst" in a "Data Analyst" search and drops relevant postings with unusual titles.
- Hourly pay is detected by a rule (values under 200 are treated as hourly), which misreads unusual pay formats.
- Even with the numbers fixed, the LLM can still phrase insights loosely or draw a conclusion stronger than the data supports.
- Niche roles often return fewer than 30 postings even after broadening. The brief then flags thin data, but its conclusions are weak.

## What's next

- A small web UI in place of the terminal prompts.
- `PostgresSaver` on Neon (`DATABASE_URL` is already in `.env`), so a paused run survives a restart.
- LangGraph Store to remember user preferences such as currency between runs.
- Running skill-extraction batches in parallel with `Send`.
- A second pause where the user approves the search plan before any postings are fetched.
- A fallback LLM provider for when Groq rate limits or fails.
