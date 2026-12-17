"""Chat with a finished brief: find the postings that match the question (BM25), then answer from those
postings and the stats only, citing postings as [P3]. Numbers in the answer go through the grounding check."""
import re

from langchain_core.messages import HumanMessage, SystemMessage
from rank_bm25 import BM25Okapi

from src.llm import NoLLM, get_llm, invoke_with_retry
from src.utils import (
    DATA_RULE,
    as_data,
    find_numbers,
    grounding_values,
    is_grounded,
    split_sentences,
    unverified_numbers,
)

TOP_K = 8
MAX_QUESTION = 500
_TOKEN = re.compile(r"[a-z0-9+#]+(?:\.[a-z0-9]+)*")
PAY_WORDS = re.compile(r"\b(pay|pays|paid|salary|salaries|ctc|lpa|compensation|earn|wage|package)\b", re.I)
NOT_IN_DATA = "That is not in the data."
_CITE = re.compile(r"\[\s*P\s*(\d+)\s*\]", re.I)  # models also write "[ P14 ]" or "[p14]"


def tokenize(text):
    return _TOKEN.findall((text or "").lower())


def skills_by_posting(values):
    """Skills per posting id: the LLM's tech and soft skills from the batches, else the keyword skills."""
    skills = {}
    for batch in values.get("batch_results") or []:
        for pid, info in batch.get("items", {}).items():
            skills[pid] = [*info.get("tech_skills", []), *info.get("soft_skills", [])]
    return skills


def posting_card(p, ref, skills):
    """What the model sees about one posting."""
    return {
        "ref": ref,
        "title": p.get("title"),
        "company": p.get("company"),
        "location": p.get("location"),
        "salary": p.get("salary_text") or None,
        "skills": skills or p.get("keyword_skills") or [],
        "text": (p.get("skills_text") or p.get("description") or "")[:500],
    }


class PostingIndex:
    """BM25 over title, company, location, salary text, skills and description. Refs are P1..Pn in run order."""

    def __init__(self, postings, skills=None):
        self.postings = postings
        self.skills = skills or {}
        docs = [tokenize(" ".join(str(x or "") for x in (
            p.get("title"), p.get("company"), p.get("location"), p.get("salary_text"),
            " ".join(self.skills.get(p.get("id")) or p.get("keyword_skills") or []),
            p.get("description"), p.get("skills_text"),
        ))) for p in postings]
        self.bm25 = BM25Okapi(docs) if postings else None

    def search(self, question, k=TOP_K):
        """Indexes of the best-matching postings. Pay questions favour postings that state pay."""
        if not self.bm25:
            return []
        scores = list(self.bm25.get_scores(tokenize(question)))
        if PAY_WORDS.search(question or ""):
            top = max(scores + [0]) or 1
            scores = [s + (top if self.postings[i].get("salary_text") or self.postings[i].get("salary_min") else 0)
                      for i, s in enumerate(scores)]
        return sorted(range(len(scores)), key=lambda i: -scores[i])[:k]

    def card(self, i):
        p = self.postings[i]
        return posting_card(p, f"P{i + 1}", self.skills.get(p.get("id")))


def _messages(question, stats, cards, bad=None):
    system = (
        "You answer a hiring manager's follow-up question about a job market brief. Rules:\n"
        "- Answer only from the stats and the postings given. If the answer isn't there, say \"not in the data\".\n"
        "- Cite the postings you use as [P3] (their ref), right after the claim.\n"
        "- Use only numbers that appear in the stats or postings. Keep it under 120 words.\n" + DATA_RULE
    )
    text = f"{as_data('stats', stats)}\n\n{as_data('postings', cards)}\n\nQuestion: {question}"
    if bad:
        text += ("\n\nYour previous answer used numbers that are not in the data: " + ", ".join(bad)
                 + ". Answer again using only numbers from the stats or postings, or none.")
    return [SystemMessage(system), HumanMessage(text)]


def _search_only(index, hits):
    """Without an LLM, chat is a search: the best-matching postings, cited, with no written answer."""
    if not hits:
        return {"answer": NOT_IN_DATA, "citations": [],
                "grounding": {"checked": 0, "grounded": 0, "regenerated": False, "removed_sentences": 0}}
    lines = []
    for i in hits[:4]:
        p = index.postings[i]
        pay = f" ({p['salary_text']})" if p.get("salary_text") else ""
        lines.append(f"[P{i + 1}] {p.get('title') or 'Untitled'} at {p.get('company') or 'an unnamed company'}{pay}")
    answer = "No LLM key is set, so this is a search rather than a written answer. Closest postings: " + "; ".join(lines) + "."
    return {"answer": answer, "citations": _citations(answer, index, set(hits)),
            "grounding": {"checked": 0, "grounded": 0, "regenerated": False, "removed_sentences": 0}}


def _citations(answer, index, allowed):
    refs, items = [], []
    for n in _CITE.findall(answer):
        i = int(n) - 1
        if i in allowed and i not in refs:
            refs.append(i)
            p = index.postings[i]
            items.append({"id": f"P{i + 1}", "title": p.get("title"), "company": p.get("company"), "url": p.get("url")})
    return items


def answer_question(values, question, llm=None):
    """Answer `question` about a finished run (its checkpointed state `values`).
    Returns {answer, citations, grounding}."""
    question = " ".join(str(question or "").split())[:MAX_QUESTION]
    stats = values.get("stats") or {}
    index = PostingIndex(values.get("postings") or [], skills_by_posting(values))
    hits = index.search(question)
    cards = [index.card(i) for i in hits]
    if not question:
        return {"answer": "Please ask a question.", "citations": [],
                "grounding": {"checked": 0, "grounded": 0, "regenerated": False, "removed_sentences": 0}}

    try:
        llm = llm or get_llm(fast=True)
    except NoLLM:
        return _search_only(index, hits)
    ground = grounding_values(stats, [str(c) for c in cards])
    answer = _CITE.sub(lambda m: f"[P{m.group(1)}]", invoke_with_retry(llm, _messages(question, stats, cards)).content.strip())
    bad = unverified_numbers(answer, ground)
    if bad:
        answer = _CITE.sub(lambda m: f"[P{m.group(1)}]", invoke_with_retry(llm, _messages(question, stats, cards, bad)).content.strip())

    # Anything still unsupported is cut, sentence by sentence
    sentences = split_sentences(answer)
    kept = [s for s in sentences if not unverified_numbers(s, ground)]
    removed = len(sentences) - len(kept)
    answer = " ".join(kept) or NOT_IN_DATA
    if removed:
        answer += " (Some figures were removed because they are not in the data.)"
    numbers = find_numbers(answer)
    return {
        "answer": answer,
        "citations": _citations(answer, index, set(hits)),
        "grounding": {"checked": len(numbers), "grounded": sum(is_grounded(n, ground) for n in numbers),
                      "regenerated": bool(bad), "removed_sentences": removed},
    }
