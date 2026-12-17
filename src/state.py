import operator
from typing import Annotated, TypedDict


class AgentState(TypedDict, total=False):
    role: str  # job title being hired for, e.g. "data engineer"
    location: str  # city or country to search in
    extra: dict  # optional details: seniority, remote, currency
    needs_clarification: bool  # true when the request is too vague to search
    questions: list[str]  # clarifying questions to show the user
    answers: dict[str, str]  # user's answers, keyed by question
    clarify_rounds: int  # how many times we've asked, to avoid looping forever
    search_plan: dict  # query terms, country code, filters for the job search
    approve_plan: bool  # pause after planning so the user can approve or edit the plan
    postings: list[dict]  # raw job postings returned by the search tool
    retry_count: int  # fetch retries so far
    errors: Annotated[list[str], operator.add]  # errors collected across nodes
    stats: dict  # computed demand, salary and skill numbers
    brief: dict  # final market brief (validated by Pydantic)
    run_notes: Annotated[list[str], operator.add]  # short log of what each node did
