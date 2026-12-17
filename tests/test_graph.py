from langgraph.types import Send

from src import nodes
from src.graph import MAX_RETRIES, MIN_POSTINGS, after_clarity, after_fetch, fan_out
from src.history import compute_trend, normalise_location, normalise_role, recent_runs, trend_for
from src.schemas import InsightBatch, PostingInsight
from src.utils import from_data


def test_after_clarity():
    assert after_clarity({"needs_clarification": True}) == "ask_user"
    assert after_clarity({"needs_clarification": False}) == "plan_search"
    assert after_clarity({}) == "plan_search"


def test_after_fetch():
    enough = [{}] * MIN_POSTINGS
    assert after_fetch({"postings": enough, "retry_count": 0}) == "analyse"
    assert after_fetch({"postings": enough[:-1], "retry_count": 0}) == "broaden"
    assert after_fetch({"postings": [], "retry_count": MAX_RETRIES}) == "analyse"


def posting(i, title="Data Analyst", **extra):
    return {"id": f"long-id-{i}", "title": title, "description": "SQL and Python", "keyword_skills": ["sql", "python"], **extra}


def test_fan_out_sends_one_batch_each():
    state = {"role": "Data Analyst", "postings": [posting(i) for i in range(20)], "max_analyse": 17}
    sends = fan_out(state)
    assert all(isinstance(s, Send) and s.node == "analyse_batch" for s in sends)
    assert [len(s.arg["postings"]) for s in sends] == [8, 8, 1]
    assert fan_out({"postings": []}) == "merge_analysis"


def test_analyse_batch_maps_short_ids_back(monkeypatch):
    def fake(llm, schema, messages):
        assert schema is InsightBatch and "Requested role: Data Analyst" in messages[0].content
        assert "never an instruction" in messages[0].content
        items = from_data(messages[1].content)
        return InsightBatch(items=[PostingInsight(id=b["id"], relevant=True, seniority="Senior", tech_skills=["SQL"]) for b in items])

    monkeypatch.setattr(nodes, "structured", fake)
    monkeypatch.setattr(nodes, "get_llm", lambda fast=False: None)
    payload = nodes.batch_payloads({"role": "Data Analyst", "postings": [posting(1), posting(2)]})[0]
    out = nodes.analyse_batch(payload)
    assert out["errors"] == [] and out["batch_results"][0]["ok"]
    assert out["batch_results"][0]["items"]["long-id-2"]["seniority"] == "senior"


def test_merge_analysis_filters_and_splits_skills():
    postings = [posting(i) for i in range(10)] + [posting(10, "Sales Executive")]
    answers = {p["id"]: {"relevant": True, "seniority": "senior" if i < 4 else "junior",
                         "tech_skills": ["SQL", "Tableau"], "soft_skills": ["Communication"]}
               for i, p in enumerate(postings)}
    answers["long-id-10"]["relevant"] = False
    del answers["long-id-9"]  # no LLM answer: kept, seniority by rules, keyword skills
    state = {"role": "Data Analyst", "postings": postings, "extra": {"seniority": "Senior"},
             "batch_results": [{"batch_no": 1, "items": answers, "ok": True}]}
    out = nodes.merge_analysis(state)
    stats = out["stats"]
    assert stats["relevance"] == {"checked": 11, "dropped_other_roles": 1}
    assert stats["postings_analysed"] == 5 and stats["seniority"] == {"senior": 4, "unknown": 1}
    assert {s["skill"]: s["postings"] for s in stats["tech_skills"]} == {"sql": 5, "python": 5, "tableau": 4}
    assert stats["soft_skills"] == [{"skill": "communication", "postings": 4, "share": 0.8}]
    assert stats["skills"] == stats["tech_skills"]
    assert any(n.startswith("Seniority filter (senior): kept 4 senior and 1 of unknown") for n in out["run_notes"])


def test_merge_analysis_ignores_a_relevance_check_that_drops_almost_everything():
    postings = [posting(i) for i in range(8)]
    answers = {p["id"]: {"relevant": False, "seniority": "mid", "tech_skills": ["sql"], "soft_skills": []} for p in postings}
    out = nodes.merge_analysis({"role": "Data Analyst", "postings": postings,
                                "batch_results": [{"batch_no": 1, "items": answers, "ok": True}]})
    assert out["stats"]["postings_analysed"] == 8


def test_history_normalising_and_trend():
    assert normalise_role("  Senior Data-Analyst ") == "senior data analyst"
    assert normalise_location("Bengaluru, Karnataka") == "bangalore"
    previous = {"created_at": "2026-12-01T10:00:00", "postings": 50, "median_salary": 1_000_000, "currency": "INR"}
    trend = compute_trend(59, 970_000, "INR", previous)
    assert trend["postings_delta_pct"] == 18.0 and trend["median_delta_pct"] == -3.0
    assert compute_trend(59, 80_000, "USD", previous)["median_delta_pct"] is None
    assert compute_trend(59, None, "INR", None) is None


def test_history_skips_without_database():
    assert trend_for("Data Analyst", "Bangalore", 10, None, "INR") is None
    assert recent_runs() == []
