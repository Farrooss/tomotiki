"""Every test runs against the tech example config unless it builds its own."""

from pathlib import Path

import pytest

from tomopress import config

REPO = Path(__file__).resolve().parent.parent
EXAMPLE = REPO / "examples" / "tech"


@pytest.fixture(autouse=True)
def example_config(monkeypatch):
    monkeypatch.setenv("TOMOPRESS_CONFIG", str(EXAMPLE))
    for var in ("TOMOPRESS_BASE_URL", "TOMOPRESS_THRESHOLD", "TOMOPRESS_MODEL", "GITHUB_REPOSITORY"):
        monkeypatch.delenv(var, raising=False)
    config.reset()
    yield
    config.reset()


def use_config(monkeypatch, path: Path, site: str, sources: str = "", topics: str = "") -> Path:
    """Write a throwaway config dir and point the engine at it."""
    path.mkdir(parents=True, exist_ok=True)
    (path / "site.yml").write_text(site)
    if sources:
        (path / "sources.yml").write_text(sources)
    if topics:
        (path / "topics.yml").write_text(topics)
    monkeypatch.setenv("TOMOPRESS_CONFIG", str(path))
    config.reset()
    return path
