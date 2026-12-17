# Changelog

## Phase 1: posting intelligence, Send parallelism, grounding, telemetry, history, tests

### Posting intelligence
- One LLM call per batch now returns a `PostingInsight` per posting: `relevant`, `seniority`
  (intern/junior/mid/senior/lead/unknown), `tech_skills`, `soft_skills`. The old skills-only batch is gone.
- The model is told to judge seniority from years of experience and duties ("lead a team"), and gets a short
  `experience_text` snippet per posting (new field, cut from the full description in `tools.py`) so it doesn't need
  the whole description.
- A schema validator maps "Senior", "Mid-Level", "Sr." to the allowed levels, so one oddly cased answer doesn't
  fail a whole batch.
- When the LLM says "unknown" (or has no answer for a posting), a rule-based guess from the title, then years of
  experience, is used instead (`seniority_from_text`).
- Irrelevant postings are dropped. Decision: if the relevance check would drop more than 75% of postings, it's
  more likely the model misread the role (titles were already word-filtered), so all are kept and a note says so.
- If a seniority is requested, postings at that level plus "unknown" are kept, with counts in run_notes. If none
  match, all levels are kept (and noted) rather than producing an empty brief.
- Skills: LLM tech skills are always merged with keyword tech skills, as before. Decision: keyword *soft* skills
  ("leadership", "communication") are only used when the LLM gave nothing for a posting, because they are often
  company boilerplate ("our leadership team").
- `SOFT_SKILLS` set and soft-skill aliases ("team player" -> teamwork, "communication skills" -> communication).
  Project and product management stay tech/domain skills.
- `stats` gains `tech_skills`, `soft_skills`, `seniority` (counts by level) and `relevance`.
  Decision: `stats["skills"]` now equals `tech_skills`, so the existing web UI chart keeps working and shows tech skills.
- Lead skills in recommendations are tech-only (soft ones are filtered out; if none remain, the top 5 tech skills).
- `postings` in state is replaced by the analysed, relevant postings after `merge_analysis`, so sample postings and
  dates in the UI match the numbers.

### Speed
- `analyse` fans out with `Send` to one `analyse_batch` per batch; `merge_analysis` combines them
  (`batch_results` uses an `operator.add` reducer). A `threading.Semaphore(3)` keeps at most 3 batches calling Groq.
- `fetch_postings` searches all titles concurrently (ThreadPoolExecutor, 4 workers). On retries, where both sources
  are wanted anyway, JSearch and JobsPipe are asked at the same time. On the first pass JobsPipe still runs only
  if JSearch returns too few, because that decision needs JSearch's count.
- Found while measuring: building the Groq clients took 4-5 s on every `get_llm()` call (SSL setup), and every
  node and batch called it. The model chain is now built once per process (cached, behind a lock so parallel
  batches don't each build one).

### Grounding guardrail
- After `write_brief`, every number in the summary, outlook reason, insights and recommendations (title, lead
  skills, salary band) is extracted and checked against the stats. Handles ₹/$, commas, lakh/LPA/L, crore, k,
  million, % and ranges ("12-15 lakh"), and allows rounding to the precision shown (and 1% for money).
- Decisions on what counts as grounded: any number in the stats (including inside strings, such as the rule-based
  outlook reason now passed as `stats.outlook_hint`), numbers in the run notes the model was shown (computed in code),
  shares as percentages, counts as a percentage of the main totals (e.g. "31 of 58" -> 53%), and the day windows and
  percentile labels the stats are named after (7, 30, 25, 50, 75). Years (1990-2100) are ignored.
  Known limit: the count-over-total rule accepts some percentages by coincidence.
- One unsupported number -> regenerate once with the list of bad numbers. Still bad -> each offending sentence is
  replaced by a template sentence built from the stats (once per field; further bad sentences dropped), and a bad
  salary band becomes p25-p75 (or empty). `state["grounding"] = {checked, grounded, fixed, regenerated,
  templated_sentences, unverified_first_draft}` and a run note: "12/12 numbers verified against computed stats".
- Insight `postings_count` is clamped to the number of postings analysed.

### Telemetry
- Every node is wrapped (in `graph.py`) to record its time and the tokens, cost and calls made inside it, via a
  context variable that worker threads inherit. Tokens come from `usage_metadata` (structured output now uses
  `include_raw=True`). `state["telemetry"]` has a merging reducer, so parallel batches add up.
- Decision: `total_ms` counts the parallel batches by their wall-clock time (`wall_ms`), not their summed time.
  It excludes time spent waiting for the user at a pause.
- `api_calls` counts real HTTP calls to the job APIs; cache hits don't count.
- `PRICES` in `llm.py`: Groq list prices for gpt-oss-120b/20b and the Llama models, plus Gemini 2.5 Flash, checked
  2026-12-18. A December 2026 gpt-oss price rise was reported by a third party but not confirmed on groq.com.
- Telemetry and grounding are attached to the brief by a new last node, `finish` (which also saves preferences and
  history). The CLI and the stream's `done` event replace the brief's copy with the final state's, which includes `finish`.
- The smoke run first printed `est. $0.0000` because `.env` sets the gpt-oss models, which weren't priced yet. Prices
  were added afterwards, and the saved sample's cost fields (`samples/data-analyst-bangalore`) were recomputed from
  its recorded token counts with the same `cost_usd` function (per-node costs shared by token count). No second live run.

### Run history and trends
- `src/history.py`: table `runs(id, created_at, role_norm, location_norm, postings, median_salary, currency,
  disclosed_share, outlook, top_skills jsonb, telemetry jsonb)`, created on first use. Role is lowercased without
  punctuation; location is the city part with common renames merged (Bengaluru -> bangalore).
- `merge_analysis` compares with the latest earlier run for the same role and city: `stats["trend"]` with postings
  and median deltas (pay only compared in the same currency) and a run note. No `DATABASE_URL` -> skipped silently;
  a database error only logs a warning.
- `GET /api/history?limit=20` (1-100) returns recent runs; no connection details are exposed.
- Not verified against a live database: the Neon host in the local `.env` no longer resolves, so the smoke run
  logged "could not read/save run history" and carried on. The SQL is plain and the code paths are unit-tested
  without a database.

### Other
- `--max-analyse` CLI flag (state field `max_analyse`).
- `build_graph` no longer connects to Postgres when a checkpointer and store are passed in.
- Web UI: only the step labels and the "next step" map gained the new nodes (`analyse_batch`, `merge_analysis`,
  `finish`), so the run log reads correctly. No other UI change.
- Tests: `tests/` with 47 pytest tests (salary parsing, periods, dedupe, aliases, once-per-posting counting,
  soft/tech split, seniority rules, outlook rules, confidence, telemetry merging, cost, grounding checker and
  template fixes, routing, Send fan-out, batch id mapping, merge filters, trends). `requirements-dev.txt`, `pytest.ini`.
