import pytest

from src import history


@pytest.fixture(autouse=True)
def no_database(monkeypatch):
    """Tests never touch a real database, even when .env sets DATABASE_URL."""
    monkeypatch.setattr(history, "DATABASE_URL", "")
