# Deploying to Vercel

The web app (`app.py` + `web/index.html`) runs as one Python function on Vercel.
Paused runs and saved preferences live in Postgres (Neon), so any instance can resume a run.

## 1. Environment variables

Add these in Vercel under Project → Settings → Environment Variables:

| Name | Required | Notes |
|---|---|---|
| `JOBSPIPE_API_KEY` | one job source is needed | JobsPipe; the only source when `RAPIDAPI_KEY` isn't set |
| `RAPIDAPI_KEY` | no | JSearch, the main source when set; JobsPipe then fills in under 20 postings and on retries |
| `GROQ_API_KEY` | no | LLM steps; without it every step uses rules and the brief is built from templates |
| `DATABASE_URL` | yes on Vercel | Neon connection string (the `-pooler` host). Without it, a paused run can't be resumed by another instance |
| `GROQ_MODEL` | no | Defaults to `llama-3.3-70b-versatile` |
| `GROQ_FAST_MODEL` | no | Defaults to `llama-3.1-8b-instant` |
| `GOOGLE_API_KEY` | no | Adds Gemini 2.5 Flash as the last fallback model |

Vercel sets `VERCEL=1` itself. The app then caches to `/tmp/scout-cache` and analyses at most 30 postings
(override with `MAX_ANALYSE`).

## 2. Steps

1. Push the repo to GitHub.
2. In Vercel: Add New → Project → import the repo. No build settings needed: Vercel detects the FastAPI app in `app.py`.
3. Add the environment variables above.
4. Deploy. The tables are created on the first request.

## 3. Testing both pauses on the live URL

- **Clarifying questions:** enter a vague request, e.g. role `Engineer`, location `Springfield`.
  The scout should stop and ask questions. Answer and press Continue.
- **Plan review:** tick "Review search plan before fetching" and run e.g. `Data analyst`, `Bangalore`.
  It stops with the title chips. Remove one, add one, change the days, then press "Looks good, fetch postings".
  The run notes at the bottom of the brief should say "User edited plan".
- **Saved preferences:** pick a currency, run once, then run again with currency set to Auto.
  The run notes should say "Used saved preference: currency=...".

## 4. Known limits

- One request can run for at most 300 seconds. A full run with many postings can get close, so on Vercel it analyses at most 30 postings and a run that hits 230s carries on in a new request from its last step.
- Free API quotas: JSearch (RapidAPI), JobsPipe and Groq all have small free tiers. Groq rate limits show up
  as slower runs (the app waits and retries, then falls back to the other model).
- The fixed FX rates in `src/utils.py` are approximate.
