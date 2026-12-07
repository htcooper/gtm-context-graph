from collections.abc import Iterator
from pathlib import Path

import pytest

from gtm_graph.store import Provenance, Store

REPO_ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(autouse=True)
def _isolated_data_dir(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Keep the real graph and saved runs out of every test."""
    monkeypatch.setenv("GTM_GRAPH_DB", str(tmp_path / "graph.db"))


@pytest.fixture
def store() -> Iterator[Store]:
    s = Store(":memory:")
    yield s
    s.close()


@pytest.fixture
def web_prov() -> Provenance:
    return Provenance(
        source_url="https://example.com/news/acme-hires",
        source_title="Acme is hiring",
        source_kind="web_research",
        retrieved_at="2026-12-06T10:00:00+00:00",
        extractor="claude-sonnet-5-5",
        confidence=0.8,
    )


@pytest.fixture
def strategy_path() -> Path:
    return REPO_ROOT / "strategy.toml"
