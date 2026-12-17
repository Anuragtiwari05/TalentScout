import functools
import logging
import os
import re
import threading
import time

from langchain_core.exceptions import OutputParserException
from langchain_core.runnables import RunnableLambda, RunnableWithFallbacks
from langchain_groq import ChatGroq
from pydantic import ValidationError

from src.config import GROQ_FAST_MODEL, GROQ_MODEL, has_key
from src.utils import record_llm_usage

log = logging.getLogger(__name__)
GEMINI_MODEL = "gemini-2.5-flash"
ON_VERCEL = bool(os.getenv("VERCEL"))
# On Vercel, never wait more than 10s for a Groq rate limit (the fallback model is usually free sooner)
MAX_RATE_LIMIT_WAIT = 10 if ON_VERCEL else 30

# USD per 1M tokens (input, output): Groq's public on-demand list prices (groq.com/pricing) and Gemini's API
# pricing, as widely listed in 2026 (checked 2026-12-18; a Dec 2026 rise for gpt-oss was reported but not confirmed).
# Free-tier keys aren't billed, so this is what a run would cost on a paid plan.
PRICES = {
    "openai/gpt-oss-120b": (0.15, 0.60),
    "openai/gpt-oss-20b": (0.075, 0.30),
    "llama-3.3-70b-versatile": (0.59, 0.79),
    "llama-3.1-8b-instant": (0.05, 0.08),
    "gemini-2.5-flash": (0.30, 2.50),
}

# Name of the model that answered the last structured()/invoke_with_retry() call
last_model_used = None


def cost_usd(model, tokens_in, tokens_out):
    """Estimated cost of one call; 0 for a model with no listed price."""
    price_in, price_out = PRICES.get(model) or PRICES.get(f"openai/{model}") or (0, 0)
    return (tokens_in * price_in + tokens_out * price_out) / 1_000_000


def _record(message, fallback_name):
    """Count a response's tokens and cost for the running node."""
    usage = getattr(message, "usage_metadata", None) or {}
    model = (getattr(message, "response_metadata", None) or {}).get("model_name") or fallback_name
    tokens_in, tokens_out = usage.get("input_tokens", 0), usage.get("output_tokens", 0)
    record_llm_usage(model, tokens_in, tokens_out, cost_usd(model, tokens_in, tokens_out))


def _name(model):
    return getattr(model, "model_name", None) or getattr(model, "model", None) or type(model).__name__


def _gemini():
    """Gemini as a last resort, only if GOOGLE_API_KEY is set (imported here so it stays optional)."""
    key = os.getenv("GOOGLE_API_KEY", "").strip()
    if not key:
        return None
    try:
        from langchain_google_genai import ChatGoogleGenerativeAI
    except ImportError:
        log.warning("GOOGLE_API_KEY is set but langchain-google-genai isn't installed, skipping Gemini fallback.")
        return None
    return ChatGoogleGenerativeAI(model=GEMINI_MODEL, temperature=0, google_api_key=key)


class NoLLM(RuntimeError):
    """No LLM key is set. Callers fall back to their rule-based path instead of reporting an error."""


NO_LLM_NOTE = "No LLM key set (GROQ_API_KEY), so this step used rules instead of the LLM."

_build_lock = threading.Lock()


def get_llm(fast=False):
    """The chosen Groq model, falling back to the other Groq model, then Gemini if configured.
    Built once per process: creating the clients takes seconds (SSL setup), and they are safe to share.
    The lock stops parallel batches from each building their own copy on a cold start."""
    with _build_lock:
        return _build_llm(fast)


@functools.lru_cache(maxsize=2)
def _build_llm(fast):
    if not has_key("GROQ_API_KEY"):
        gemini = _gemini()
        if gemini:
            return gemini
        raise NoLLM(NO_LLM_NOTE)
    key = os.getenv("GROQ_API_KEY", "").strip()
    names = [GROQ_FAST_MODEL, GROQ_MODEL] if fast else [GROQ_MODEL, GROQ_FAST_MODEL]
    # On Vercel the Groq client mustn't retry by itself: it can wait a minute on a 429 before we see it
    retries = 0 if ON_VERCEL else 2
    models = [ChatGroq(model=name, temperature=0, api_key=key, max_retries=retries) for name in names]
    gemini = _gemini()
    if gemini:
        models.append(gemini)
    return models[0].with_fallbacks(models[1:])


def _models(llm):
    if isinstance(llm, RunnableWithFallbacks):
        return [llm.runnable, *llm.fallbacks]
    return [llm]


def _parsed(name):
    """Unpack an include_raw answer: count its tokens, then return the parsed object or raise so the next model is tried."""
    def unpack(out):
        global last_model_used
        _record(out.get("raw"), name)
        if out.get("parsing_error") is not None or out.get("parsed") is None:
            raise OutputParserException(f"{name}: {out.get('parsing_error') or 'no structured answer'}")
        last_model_used = name
        return out["parsed"]
    return RunnableLambda(unpack)


def _is_rate_limit(e):
    text = str(e).lower()
    return "429" in text or "rate limit" in text or "rate_limit" in text


def _rate_limit_wait(e):
    """Seconds Groq asks us to wait ("try again in 7.5s"), capped; 5s if it doesn't say."""
    m = re.search(r"try again in (?:(\d+)m)?(\d+(?:\.\d+)?)s", str(e))
    wait = (int(m.group(1) or 0) * 60 + float(m.group(2))) if m else 5
    return min(wait, MAX_RATE_LIMIT_WAIT)


def _is_bad_output(e):
    # Groq reports a malformed function call as a 400 with "tool_use_failed"
    return isinstance(e, (ValidationError, OutputParserException)) or "tool_use_failed" in str(e)


def structured(llm, schema, messages, retries=2):
    """Call the LLM and parse its answer into `schema`, retrying bad output and rate limits.

    Each model gets its own structured-output chain, so an error or malformed answer
    from one falls through to the next before we retry.
    """
    # include_raw keeps the AIMessage, which carries the token usage
    chains = [m.with_structured_output(schema, include_raw=True) | _parsed(_name(m)) for m in _models(llm)]
    chain = chains[0].with_fallbacks(chains[1:])
    for attempt in range(retries + 1):
        try:
            return chain.invoke(messages)
        except Exception as e:
            if attempt == retries:
                raise
            if _is_rate_limit(e):
                time.sleep(_rate_limit_wait(e))
            elif not _is_bad_output(e):
                raise


def invoke_with_retry(runnable, messages, retries=2):
    """Plain invoke that waits out rate limits (same capped wait as structured)."""
    global last_model_used
    for attempt in range(retries + 1):
        try:
            result = runnable.invoke(messages)
            _record(result, last_model_used or "unknown")
            last_model_used = (getattr(result, "response_metadata", None) or {}).get("model_name") or last_model_used
            return result
        except Exception as e:
            if attempt == retries or not _is_rate_limit(e):
                raise
            time.sleep(_rate_limit_wait(e))
