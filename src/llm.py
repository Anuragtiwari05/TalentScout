import logging
import os
import time

from langchain_core.exceptions import OutputParserException
from langchain_core.runnables import RunnableLambda, RunnableWithFallbacks
from langchain_groq import ChatGroq
from pydantic import ValidationError

from src.config import GROQ_FAST_MODEL, GROQ_MODEL, get_required

log = logging.getLogger(__name__)
GEMINI_MODEL = "gemini-2.5-flash"

# Name of the model that answered the last structured()/invoke_with_retry() call
last_model_used = None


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


def get_llm(fast=False):
    """The chosen Groq model, falling back to the other Groq model, then Gemini if configured."""
    key = get_required("GROQ_API_KEY")
    names = [GROQ_FAST_MODEL, GROQ_MODEL] if fast else [GROQ_MODEL, GROQ_FAST_MODEL]
    models = [ChatGroq(model=name, temperature=0, api_key=key) for name in names]
    gemini = _gemini()
    if gemini:
        models.append(gemini)
    return models[0].with_fallbacks(models[1:])


def _models(llm):
    if isinstance(llm, RunnableWithFallbacks):
        return [llm.runnable, *llm.fallbacks]
    return [llm]


def _remember(name):
    def record(result):
        global last_model_used
        last_model_used = name
        return result
    return RunnableLambda(record)


def _is_rate_limit(e):
    text = str(e).lower()
    return "429" in text or "rate limit" in text or "rate_limit" in text


def _is_bad_output(e):
    # Groq reports a malformed function call as a 400 with "tool_use_failed"
    return isinstance(e, (ValidationError, OutputParserException)) or "tool_use_failed" in str(e)


def structured(llm, schema, messages, retries=2):
    """Call the LLM and parse its answer into `schema`, retrying bad output and rate limits.

    Each model gets its own structured-output chain, so an error or malformed answer
    from one falls through to the next before we retry.
    """
    chains = [m.with_structured_output(schema) | _remember(_name(m)) for m in _models(llm)]
    chain = chains[0].with_fallbacks(chains[1:])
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
    global last_model_used
    for attempt in range(retries + 1):
        try:
            result = runnable.invoke(messages)
            last_model_used = (getattr(result, "response_metadata", None) or {}).get("model_name") or last_model_used
            return result
        except Exception as e:
            if attempt == retries or not _is_rate_limit(e):
                raise
            time.sleep(5)
