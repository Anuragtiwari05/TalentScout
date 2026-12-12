# Talent Market Scout: write-up

## Architecture

The agent is a LangGraph `StateGraph` over one `AgentState` dict: the request, clarifying Q&A, the search plan,
raw postings, computed stats, the brief, plus `errors` and `run_notes`, which append across nodes.

The nodes are `intake → check_clarity → (ask_user) → plan_search → approve_plan → fetch_postings → (broaden) → analyse → write_brief`.
Each node does one job, so failures stay local: a crash becomes an entry in `errors` and the run carries on with a fallback.

The LLM handles judgement: is the request clear, which titles to search, which skills a posting asks for, and the prose.
Every number (counts, recency, pay percentiles, skill shares) is computed in Python from the postings, so each figure
traces back to them. Confidence tags are recomputed from each insight's posting count, so the model can't inflate them.

Models: a big and a fast Groq model (`gpt-oss-120b` and `gpt-oss-20b` in the samples). Errors or malformed output
fall through to the other Groq model, then Gemini 2.5 Flash if a Google key is set. The brief records which model wrote it.

Jobs come from JSearch (Google for Jobs) with JobsPipe as a fallback. They replaced Adzuna, whose free tier only
allows 25 test calls.

## Human-in-the-loop

There are two pauses, both built on `interrupt()` and resumed with `Command(resume=...)`:

- **Clarify:** if the role or location is vague ("Engineer", "Texas"), the agent asks up to three questions. It asks
  at most two rounds, then proceeds. Answers like "no preference" are recorded as assumptions instead of asking again.
- **Plan approval (optional):** the user sees the titles, location and date range, can add or remove titles, and approves.

State is checkpointed in Postgres on Neon, so a different serverless instance can resume a paused run, which matters
on Vercel. A Postgres store also keeps per-user preferences (currency, seniority).

## Failure modes

- **JSearch** returns 10 postings a page on small free quotas. Below 20 postings, or on any retry, JobsPipe is added
  and cross-source duplicates removed. Thin searches still give thin briefs, labelled as such.
- **Pay in India is mostly missing**: 2 of 58 Bangalore postings gave pay, so no band is suggested. Much of the pay
  found is parsed from description text by regex, which can misread figures; implausible values are dropped.
- **Skills:** the LLM reads the requirements part of each description and keyword matching reads all of it, and the
  two are merged. When the LLM returns nothing, keywords alone count (2 of 58 postings in the Bangalore sample).
- **Relevance** is a keyword filter on titles. It can drop a valid posting or keep a loosely related one.
- **FX rates are fixed**, so converted pay is approximate.
- **Seniority is matched on titles only**, so a "junior" search can include mid and senior postings and skew pay upward (the Austin junior median came out around $147k).
- **Soft skills** like "communication" are counted alongside technical skills; the next step is to report them separately.
- **The LLM's phrasing** can overstate a trend even when the numbers are right; the figures are checked, the adjectives are not.

## What's next

- Live FX rates, and JobsPipe's salary benchmarks to fill the India pay gap.
- An eval set for skill extraction and clarity checks.
- Trend tracking: rerun a saved search weekly and show what changed.
- A semantic relevance filter instead of word overlap.
