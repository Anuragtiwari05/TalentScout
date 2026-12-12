# Agent graph

Generated from `build_graph().get_graph().draw_mermaid()`. Solid arrows are fixed edges, dotted arrows are conditional.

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

## Routing decisions

- **After `check_clarity`** (`after_clarity`): if the LLM judged the request vague and returned questions, go to `ask_user`, which pauses the run with `interrupt()`. Otherwise go to `plan_search`.
- `ask_user` always loops back to `check_clarity`. After 2 rounds of questions, `check_clarity` stops asking and moves on with assumptions.
- **After `fetch_postings`** (`after_fetch`): if there are at least 30 postings (`MIN_POSTINGS`), go to `analyse`. Otherwise go to `broaden`, which loosens the search and loops back to `fetch_postings`.
- `broaden` runs at most 2 times (`MAX_RETRIES`). After that the graph analyses whatever it has, even if that is zero postings.
