import time

from langchain_core.exceptions import OutputParserException
from langchain_groq import ChatGroq
from pydantic import ValidationError

from src.config import GROQ_FAST_MODEL, GROQ_MODEL, get_required


def get_llm(fast=False):
    return ChatGroq(
        model=GROQ_FAST_MODEL if fast else GROQ_MODEL,
        temperature=0,
        api_key=get_required("GROQ_API_KEY"),
    )


def _is_rate_limit(e):
    text = str(e).lower()
    return "429" in text or "rate limit" in text or "rate_limit" in text


def _is_bad_output(e):
    # Groq reports a malformed function call as a 400 with "tool_use_failed"
    return isinstance(e, (ValidationError, OutputParserException)) or "tool_use_failed" in str(e)


def structured(llm, schema, messages, retries=2):
    """Call the LLM and parse its answer into `schema`, retrying bad output and rate limits."""
    chain = llm.with_structured_output(schema)
    for attempt in range(retries + 1):
        try:
            return chain.invoke(messages)
        except Exception as e:
            if attempt == retries:
                raise
            if _is_rate_limit(e):
                time.sleep(5)
            elif not _is_bad_output(e):
                raise


def invoke_with_retry(runnable, messages, retries=2):
    """Plain invoke that waits out rate limits (same 5s backoff as structured)."""
    for attempt in range(retries + 1):
        try:
            return runnable.invoke(messages)
        except Exception as e:
            if attempt == retries or not _is_rate_limit(e):
                raise
            time.sleep(5)
