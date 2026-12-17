"""The app runs on whatever keys are set: JobsPipe alone is enough, and without an LLM key every step uses rules."""
import pytest
from langgraph.checkpoint.memory import MemorySaver
from langgraph.store.memory import InMemoryStore

from src import chat, config, llm, tools
from src.graph import build_graph


@pytest.fixture
def no_keys(monkeypatch):
    for key in ("GROQ_API_KEY", "GOOGLE_API_KEY", "RAPIDAPI_KEY", "JOBSPIPE_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    llm._build_llm.cache_clear()
    yield monkeypatch
    llm._build_llm.cache_clear()


def fake_jobspipe(n, title="Data Analyst"):
    def fetch(title_, location, country, max_days_old, limit=25):
        return {"postings": [{
            "id": f"jobspipe-{title_}-{i}", "title": f"{title} {i}", "company": f"Company {i % 7}", "location": "Bengaluru",
            "salary_min": 600000 + i * 20000, "salary_max": 900000 + i * 20000, "salary_currency": "INR", "salary_period": "YEAR",
            "salary_text": None, "salary_is_predicted": False, "created": "2026-12-10", "description": "SQL, Python and Tableau.",
            "skills_text": "SQL, Python, Tableau", "experience_text": "2-4 years", "keyword_skills": ["sql", "python", "tableau"],
            "url": f"https://example.com/{title_}/{i}", "source": "jobspipe"} for i in range(n)], "error": None}
    return fetch


def test_setup_needs_only_one_job_source(no_keys):
    assert "No job source" in config.setup_problem()
    no_keys.setenv("JOBSPIPE_API_KEY", "x")
    assert config.setup_problem() is None
    no_keys.setenv("JOBSPIPE_API_KEY", "PASTE_YOUR_KEY")
    assert config.setup_problem() is not None


def test_no_llm_key_raises_the_quiet_error(no_keys):
    with pytest.raises(llm.NoLLM):
        llm.get_llm()


def test_search_uses_jobspipe_when_there_is_no_rapidapi_key(no_keys):
    no_keys.setattr(tools, "fetch_jobspipe", fake_jobspipe(5))
    no_keys.setattr(tools, "fetch_jsearch", lambda *a, **k: pytest.fail("JSearch must not be called without its key"))
    out = tools.search_jobs.invoke({"title": "Data Analyst", "location": "Bangalore"})
    assert out["total"] == 5 and out["sources_used"] == {"jobspipe": 5} and out["error"] is None


def test_whole_run_without_llm_or_rapidapi(no_keys):
    no_keys.setenv("JOBSPIPE_API_KEY", "x")
    no_keys.setattr(tools, "fetch_jobspipe", fake_jobspipe(30))
    graph = build_graph(MemorySaver(), InMemoryStore())
    config_ = {"configurable": {"thread_id": "no-llm", "user_id": "test"}}
    values = graph.invoke({"role": "Data Analyst", "location": "Bangalore", "extra": {}, "answers": {}}, config_)
    brief, stats = values["brief"], values["stats"]
    assert brief["hiring_outlook"] in ("Favourable", "Competitive", "Hard to fill")
    assert stats["postings_analysed"] >= 30 and stats["salary"]["median"]
    assert not [e for e in values.get("errors", []) if "GROQ" in e or "LLM" in e]
    assert any("No LLM key set" in n for n in values["run_notes"])
    assert values["grounding"]["checked"] == values["grounding"]["grounded"]

    answer = chat.answer_question(values, "Which companies pay the most?")
    assert answer["answer"].startswith("No LLM key is set") and answer["citations"]
