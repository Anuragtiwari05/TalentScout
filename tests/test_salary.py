import pytest

from src.utils import annual_salary, parse_salary_text, salary_stats


@pytest.mark.parametrize("text, expected", [
    ("CTC: 6-10 LPA", (600_000, 1_000_000, "YEAR", "INR")),
    ("Salary up to 8 lakh per annum", (800_000, 800_000, "YEAR", "INR")),
    ("₹6,00,000 - ₹10,00,000 a year", (600_000, 1_000_000, "YEAR", "INR")),
    ("$80,000 - $100,000", (80_000, 100_000, "YEAR", "USD")),
    ("$120k-$150k base", (120_000, 150_000, "YEAR", "USD")),
    ("$45/hr", (45, 45, "HOUR", "USD")),
    ("Rs. 50,000 per month", (50_000, 50_000, "MONTH", "INR")),
])
def test_parse_salary_text(text, expected):
    pay = parse_salary_text(text)
    assert (pay["min"], pay["max"], pay["period"], pay["currency"]) == expected


@pytest.mark.parametrize("text", [None, "", "Competitive salary", "Call 9876543210", "Funding of $2,000,000,000"])
def test_parse_salary_text_ignores_non_pay(text):
    assert parse_salary_text(text) is None


@pytest.mark.parametrize("posting, amount", [
    ({"salary_min": 40, "salary_max": 50, "salary_period": "HOUR", "salary_currency": "USD"}, 45 * 2080),
    ({"salary_min": 50_000, "salary_max": 70_000, "salary_period": "MONTH"}, 60_000 * 12),
    ({"salary_min": 900_000, "salary_period": "YEAR"}, 900_000),
    ({"salary_min": 1000, "salary_period": "WEEK", "salary_currency": "USD"}, 52_000),
    ({"salary_min": 300, "salary_period": "DAY", "salary_currency": "USD"}, 78_000),
    ({"salary_min": 50, "salary_currency": "USD"}, 50 * 2080),  # no period and small: hourly
])
def test_annual_salary_periods(posting, amount):
    assert annual_salary(posting)["amount"] == pytest.approx(amount)


def test_annual_salary_falls_back_to_text_and_rejects_implausible():
    assert annual_salary({"salary_text": "8-12 LPA"}) == {"amount": 1_000_000, "currency": "INR", "source": "text"}
    assert annual_salary({"salary_min": 10, "salary_period": "YEAR"}) is None  # 10 INR a year is a misread
    assert annual_salary({"salary_min": 900_000, "salary_is_predicted": True}) is None
    assert annual_salary({"salary_min": 900_000, "salary_period": "YEAR", "salary_currency": "XYZ"}) is None


def test_salary_stats_converts_and_needs_three():
    postings = [{"salary_min": v, "salary_period": "YEAR"} for v in (600_000, 900_000, 1_200_000)]
    postings.append({"salary_min": 10_000, "salary_period": "YEAR", "salary_currency": "USD"})
    stats = salary_stats(postings + [{}], "INR", "INR")
    assert stats["n_with_pay"] == 4 and stats["conversions"] == {"USD": 1}
    assert stats["median"] == 865_000 and stats["disclosed_share"] == 0.8
    thin = salary_stats(postings[:2], "INR", "INR")
    assert thin["median"] is None and "fewer than 3" in thin["reason"]
