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
	approve_plan(approve_plan)
	fetch_postings(fetch_postings)
	broaden(broaden)
	analyse(analyse)
	analyse_batch(analyse_batch)
	merge_analysis(merge_analysis)
	write_brief(write_brief)
	finish(finish)
	__end__([<p>__end__</p>]):::last
	__start__ --> intake;
	analyse -.-> analyse_batch;
	analyse -.-> merge_analysis;
	analyse_batch --> merge_analysis;
	approve_plan --> fetch_postings;
	ask_user --> check_clarity;
	broaden --> fetch_postings;
	check_clarity -.-> ask_user;
	check_clarity -.-> plan_search;
	fetch_postings -.-> analyse;
	fetch_postings -.-> broaden;
	intake --> check_clarity;
	merge_analysis --> write_brief;
	plan_search --> approve_plan;
	write_brief --> finish;
	finish --> __end__;
	classDef default fill:#f2f0ff,line-height:1.2
	classDef first fill-opacity:0
	classDef last fill:#bfb6fc
```

`analyse` fans out with `Send`: one `analyse_batch` per batch of postings, run in parallel (at most 3 talking to Groq at once), then `merge_analysis` combines them.
