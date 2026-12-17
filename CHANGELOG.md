# Changelog

## Every key optional, and a smoother globe

### Run on the keys you have
- `RAPIDAPI_KEY` and `GROQ_API_KEY` are no longer required. A run only refuses to start when there is no job source at
  all (neither `JOBSPIPE_API_KEY` nor `RAPIDAPI_KEY`), and the message says so.
- **No RapidAPI key:** JSearch is skipped without an error, and JobsPipe becomes the only source.
- **No Groq key:** `get_llm` raises `NoLLM` (or uses Gemini, if `GOOGLE_API_KEY` is set). Every node already had a
  rule-based fallback; it now uses it quietly, with one run note instead of an error on every step:
  - no clarifying questions;
  - a default plan with title variants and a country guessed from the location (`guess_country`: us, gb, else in),
    where it used to always assume India;
  - relevance, level and skills from rules and keywords;
  - the template brief, which is still checked for grounding.
- **Chat without an LLM:** it returns the best-matching postings, cited. The JD generator already fell back to common
  phrases.
- `GET /api/health` now reports which keys are set, as true or false only, so a deploy can be checked from outside.
- New tests in `tests/test_optional_keys.py` cover: setup needs one job source; `NoLLM`; JobsPipe-only search; and a
  whole graph run, plus chat, with no LLM and no RapidAPI key.

### Smoother loading
- **The intro was the main cause of jank.** Tweening `hexPolygonAltitude` makes three-globe rebuild every hexagon's
  geometry on every frame, and the intro did that 7 times over. Now each country's mesh is built once at its final
  height. Countries are added 16 at a time, so building the hexagons never blocks a frame for long. Each mesh then
  flies down by scale and fades in, using one animation loop over transforms only.
- **The hero no longer waits for globe.gl** (about 500 KB gzipped). globe.gl and the atlas are preloaded, and the script
  is run after the intro has settled (650 ms), so parsing it doesn't stutter the intro. Calls made before then are
  queued and replayed.
- **Fonts no longer block the first paint.** They load in the background with `media="print"` swapped on load. The
  hero is hidden only for its first frame, with a 2.5 s safety net.
- **Lighter rendering:**
  - The intro is shorter: the form is visible and focused after about 0.8 s.
  - The renderer's pixel ratio is capped at 1.5 (1 on low-power devices).
  - Bloom loads when the browser is idle and renders at half resolution.
  - The pause scene's backdrop blur went from 6px to 4px.

## Redesign: job market globe

The Phase 3 page was rejected and replaced; none of its look was kept. The backend API and NDJSON events are unchanged.

- **Files:** `web/index.html`, `web/styles.css`, `web/app.js` (stream client, mission panel, pauses, brief, chat, JD,
  history) and `web/globe.js`. `app.py` now serves files from `web/` with explicit content types, because on Windows
  `mimetypes` can say `text/plain` for `.js` and browsers refuse that for modules. It never serves anything outside
  `web/`, and new tests in `tests/test_web.py` cover this. `vercel.json` already includes `web/**`.
- **The brief was cut off.** It ended at "Ambient life before any search: pins + soft". The rest was decided here:
  - Soft pulsing rings on hiring hubs, with arcs passing between them.
  - The camera flies to the searched place, and arcs stream in while fetching. Wider arcs show the search being widened.
  - A mint ring marks each parallel batch, and amber marks a pause.
  - Pins in the outlook colour mark the result. Past runs show as pins too.
- **Libraries:**
  - globe.gl 2.46.2 as its UMD bundle, which contains three r185. Decision: the jsDelivr `+esm` build pulls in four
    different three.js versions (about 5.7 MB).
  - Bloom uses `UnrealBloomPass` from three@0.185.1, the version that matches the bundle. Its render call is wrapped,
    so a failure turns bloom off instead of breaking the globe.
  - GSAP 3.12.5 with ScrollTrigger, and Lenis 1.1.20.
  - Fonts from Fontsource on jsDelivr.
- **Atlas:** world-atlas `countries-110m.json` (108 KB) through a small TopoJSON decoder, so there is no extra library.
  Antarctica is left out.
- **Places:** without a geocoding API, a table of about 90 cities, states and regions is used, plus country centroids
  from the atlas. "Remote" or an unknown place keeps the globe rotating instead of guessing.
- **Mission panel:** seven stages mapped from the real nodes. A step event means that node finished. Broaden shows
  "widened n/2", and batches add a chip each because their number isn't known before they start. Grounding shows
  "x/y" at the end.
- **Kept:** validation, both pauses (questions and plan chips, blank answers as "no preference"), auto-continue on
  `continue` or a dropped connection (up to 4 times), chat with typed answers and citation chips, the JD modal with
  copy and download, history (localStorage briefs plus `/api/history`), JSON and Markdown downloads, copy summary,
  and printing as a light memo.
- **Accessibility:**
  - The run log and status are `aria-live`, and the pause card is an assertive dialog.
  - Decoded text carries an `aria-label` with the final text.
  - The main page is `inert` while the drawer is open, and Escape closes it.
  - Focus rings are visible. Muted text on the background is about 5.3:1.
- **Checks:**
  - 61 tests pass (3 new web tests) and 137/137 offline eval checks pass. uvicorn served `/`, the CSS and both JS
    files with the right types.
  - In jsdom, with a fake NDJSON stream, a whole run went through with no errors: validation, both pauses, broaden,
    auto-continue, two batches, done, brief, chat, JD and the history cards. `globe.js` was also driven with a stub
    globe.gl and the real atlas (176 countries, place lookups, every mode).
  - Not checked: real WebGL rendering and bloom, because no browser was used.

## Phase 3: cinematic pixel UI with live agent graph

Only `web/index.html` changed; the backend API and NDJSON events are the same. Fonts come from Fontsource and the
libraries from jsDelivr (GSAP 3.12.5, ScrollTrigger, Lenis 1.1.20). Everything still works if they fail to load,
just without the smooth scrolling and the stamp animation.

- **Structure:** one file, in sections: tokens, film texture, pixel engine, intro, graph, scan scene, ticker and log,
  stream client, form, pause scenes, renderers, chat, JD, history and start. It is about 1,700 lines. That is a little
  over the ~1,600 target, because the blank lines between functions were kept for readability.
- **Pixel engine:** `Pixel.reveal/dissolve/decode/count/type`. Decision: the canvas cannot take a real screenshot of the
  DOM, so `reveal` draws the element's layout itself. Single-line text is drawn with `fillText` in the computed font,
  wrapped text as ink bars, and controls, bars and SVGs as outlines or blocks. Once pixelated, this reads as the element.
  The overlay is DPR-aware (capped at 2x).
- **Intro:** shown once per session and skippable with the button, Esc, Enter or a click. It never plays with reduced motion.
- **Live graph:** an SVG of the real nodes, plus a "grounding" node that lights when `write_brief` finishes, with its
  verified count shown at the end. Decision: the number of parallel batches isn't sent before they start, so three
  placeholder batch nodes fan out. More are added as `analyse_batch` steps arrive, and unused ones are removed at
  `merge_analysis`. The layout is horizontal from 640px and vertical below that.
- **Ticker:** elapsed time runs on the client. LLM calls, tokens and cost appear when the run ends, because telemetry
  only arrives in the `done` event.
- **Scan scene:** while fetching, the cards are anonymous, because the stream sends no postings until `done`. At `done`
  they replay with real numbers: kept postings use the sample companies' initials, duplicates come from the
  "Removed N duplicates" run notes, and struck-out cards are `relevance.dropped_other_roles` plus the unrelated-title
  and other-level drops.
- **Pauses:** a scene that dims and blurs the page, pixel-reveals the card and dissolves it on Continue. Both pauses,
  title chips, blank answers as "no preference" and the answered-questions list work as before.
- **Brief:** sections reveal on scroll with ScrollTrigger and Lenis. The title decodes, the stamp lands with a 2px/120ms
  shake, the figures count up, the salary strip draws and then drops the median in, the tech bars grow in turn, soft
  skills get their own quieter list, and findings rows decode. Trend chips come from `stats.trend`, and the grounding
  badge shows "x/y numbers verified".
- **Chat drawer and JD modal:** answers type out, citations show as pixel chips that link to the postings, and the
  grounding line appears under each answer. The JD modal can copy the JD or download it as `.md`.
- **History:** the last 8 full briefs are saved in localStorage, so clicking one reloads it. Runs that are only in
  `/api/history` (the server keeps summaries) show a short view and a "run this again" button that fills in the form.
- **Kept:** validation, auto-continue on `continue` or a dropped connection (up to 4 times), JSON and Markdown
  downloads, copy summary, and printing (always the light memo, with all sections expanded and fully drawn).
- **Checks:** 58 tests and 137/137 offline eval checks pass, and `GET /` returns 200 from uvicorn. The page was not
  opened in a browser, as instructed, so the animations have not been checked by eye.

## Phase 2: chat with brief, JD generator, evals + CI, MCP server, Docker, rate limits

### Chat with your brief (`src/chat.py`)
- BM25 (`rank_bm25`) over each posting's title, company, location, salary text, skills (the LLM's per-posting
  skills from `batch_results`, else keyword skills) and description, built from the checkpointed state
  (`graph.get_state`). Postings are numbered P1..Pn in run order, so a citation always means the same posting.
- Decision: pay questions ("which pays most?") lift postings that state pay, since BM25 alone can't match "pays" to "8-12 LPA".
- Top 8 postings plus the stats go to the fast Groq model with rules: only this data, cite [P3], say "not in the
  data" otherwise. Posting text sits inside `<postings>` tags.
- Grounding: numbers must appear in the stats or the retrieved postings. One regeneration with the bad numbers;
  any sentence still unsupported is removed and the answer says so.
- Found in the smoke run: the model sometimes writes `[ P14 ]`; citations now accept spaces and lower case and
  are normalised to `[P14]`.
- `POST /api/chat` streams `answer`, `citations` and a `grounding` line. Decision: the answer is sent whole, after the
  check, rather than token by token, because a streamed sentence can't be taken back if its number fails the check.
  The UI can still type it out.
- CLI: "Ask a follow-up (Enter to quit):" after every run (`--no-chat` to skip).

### JD generator (`src/jd.py`)
- The model writes only the summary and responsibilities, from up to 25 responsibility-like sentences common in
  the postings (start with an action verb, 4-25 words, counted across postings). Title, must-have skills (tech
  skills in at least 25% of postings, max 6, else the top 3), nice-to-have (next 5), soft skills, salary band
  (the brief's band, else p25-p75, else "to be discussed") and work mode come from code.
- Any summary sentence or bullet with a number not in the stats is dropped. Without an LLM, the most common
  phrases are used as they are.
- `POST /api/jd` returns `{jd, markdown, grounding}`; the CLI's `--jd` writes `jd.md` and `jd.json`.

### Evals (`evals/`)
- 15 cases in `cases.yaml`. Offline mode (default) replays recorded JSearch pages with deterministic fake LLMs
  (`evals/fakes.py`) that ask about vague requests, plan from answers, judge postings by rules, and write a brief
  whose first draft always contains one invented number. One case keeps the bad number after regeneration, so the
  template fallback is exercised too. `--live` uses the real APIs with `--max-analyse 15`.
- Fixtures: `--record` runs against `.cache` and copies the files actually read into `evals/fixtures/cache`, slimmed
  to the fields the agent uses (788 KB). JobsPipe is skipped offline because its cache key contains today's date.
- Synthetic fixtures (malformed salary text, prompt injection, empty results) are generated as raw JSearch jobs and
  go through the normal cleaning, so the injection guard is tested where it runs.
- `SCOUT_SIMULATE_API_ERROR=1` (or `tools.SIMULATE_API_ERROR`) makes `search_jobs` fail, for the API error case.
- Checks: no crash, asked when expected, broadened exactly when the rule says (recomputed after every fetch),
  schema, 100% grounded, outlook equal to the rules (live mode: may differ if a reason is given), soft/tech split,
  and per-case expectations. Results: `evals/results.md`, 137/137 offline.
- First recording showed 2 failures that were bugs in the check (it read the plan after `broaden` widened it);
  the check now records the plan as `plan_search` made it.

### CI
- `.github/workflows/ci.yml`: Python 3.12, `requirements.txt` + `requirements-dev.txt` (pytest, pyyaml), pytest,
  offline evals, eval table in the job summary. No secrets.

### MCP server
- `mcp_server.py` with `scout_market` and `get_history`. Decision: the installed SDK is `mcp` 2.x, where FastMCP
  was renamed `MCPServer`; the server imports `MCPServer` and falls back to `FastMCP` for 1.x
  (`requirements-mcp.txt`: `mcp>=1.9`).
- If answers were given but the agent still asks, the remaining questions get "no preference", so one follow-up call is
  always enough. Plan review is auto-approved. Not deployed to Vercel.

### Docker
- `python:3.12-slim`, non-root user, uvicorn on 8000. Compose runs the app, plus Postgres 16 under the `db` profile.
  Built and started locally: `/` and `/api/health` return 200.

### Safety and limits
- Rate limit on `POST /api/run` only (resume, continue, chat and JD belong to a run already counted): 6 per IP per
  hour, in a `run_limits` table when `DATABASE_URL` works, else in memory. IPs are stored as a SHA-256 prefix,
  never as they are. The client IP is the first `X-Forwarded-For` entry (Vercel). `RATE_LIMIT_PER_HOUR=0` turns it off.
  429 body: `{"detail": "...try again in about N minutes.", "retry_after": seconds}` plus a `Retry-After` header.
- Prompt-injection guard: at ingestion (`tools._clean`), sentences that address a model ("ignore previous
  instructions", "you are now", "system:", "act as an AI") and fake delimiter tags are removed from titles,
  descriptions and salary text. Every prompt that carries posting text wraps it in `<postings>` (stats in `<stats>`)
  with a system rule that tagged text is data.
- Validation: role and location 2-80 characters, options up to 64, questions up to 500; anything with `<`, `>`,
  HTML entities or `javascript:` is refused. Errors come back as one readable `detail` sentence (422).
- Web UI: the only change is that a non-200 response shows the server's `detail` message (so the 429 and
  validation messages are visible) instead of "The server returned 429".

### Smoke run
- One live run: Data Analyst, Bangalore, `--max-analyse 20 --jd` with one follow-up question. 17.1 s, 7 LLM calls,
  est. $0.0026, 9/9 numbers verified; JD written; chat answer 3/3 numbers verified. That run exposed the spaced
  citation format (fixed above, with a test). `samples/data-analyst-bangalore` now holds this run, including `jd.md`.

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
