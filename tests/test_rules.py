from src.utils import confidence_for, merge_telemetry, outlook_hint, telemetry_line


def test_confidence_for():
    assert [confidence_for(n) for n in (0, 9, 10, 29, 30, 200)] == ["Low", "Low", "Medium", "Medium", "High", "High"]


def test_outlook_thin_data_is_hard_to_fill():
    label, reason = outlook_hint({"posted_last_7d": 3, "with_date": 5}, {"median": 1}, 5, ["sql"])
    assert label == "Hard to fill" and "Only 5 postings" in reason


def test_outlook_fast_market_is_competitive():
    label, _ = outlook_hint({"posted_last_7d": 20, "with_date": 30}, {"median": 1}, 30, ["sql"])
    assert label == "Competitive"


def test_outlook_hidden_pay_is_competitive():
    label, reason = outlook_hint({"posted_last_7d": 5, "with_date": 60}, {"median": 1, "disclosed_share": 0.1}, 60, ["sql"])
    assert label == "Competitive" and "Under 20%" in reason


def test_outlook_default_and_missing_data_note():
    label, reason = outlook_hint({"posted_last_7d": 5, "with_date": 40}, {"median": None, "disclosed_share": 0.5}, 40, [])
    assert label == "Favourable"
    assert "No salary or skills data" in reason


def test_merge_telemetry_sums_and_uses_wall_time():
    a = {"nodes": {"fetch": {"ms": 100, "runs": 1, "tokens_in": 10, "tokens_out": 2, "cost_usd": 0.001}},
         "models": {"m": {"calls": 1, "tokens_in": 10, "tokens_out": 2, "cost_usd": 0.001}}, "llm_calls": 1, "api_calls": 2}
    b = {"nodes": {"batch": {"ms": 300, "runs": 1, "tokens_in": 5, "tokens_out": 5, "cost_usd": 0.002}}, "llm_calls": 1}
    c = {"nodes": {"batch": {"ms": 300, "runs": 1, "tokens_in": 5, "tokens_out": 5, "cost_usd": 0.002}}, "llm_calls": 1}
    wall = {"nodes": {"batch": {"wall_ms": 350}}}
    t = merge_telemetry(merge_telemetry(merge_telemetry(merge_telemetry({}, a), b), c), wall)
    assert t["nodes"]["batch"]["ms"] == 600 and t["nodes"]["batch"]["runs"] == 2
    assert t["total_ms"] == 100 + 350  # parallel batches count once, by wall time
    assert t["total_cost_usd"] == 0.005 and t["llm_calls"] == 3 and t["api_calls"] == 2
    assert t["tokens_in"] == 20 and t["models"]["m"]["calls"] == 1
    assert telemetry_line(t).startswith("Telemetry: 0.5s, 3 LLM calls")


def test_cost_usd():
    from src.llm import cost_usd

    assert cost_usd("openai/gpt-oss-120b", 1_000_000, 1_000_000) == 0.75
    assert cost_usd("gpt-oss-20b", 2_000_000, 0) == 0.15
    assert cost_usd("unknown-model", 10, 10) == 0
