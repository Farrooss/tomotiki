"""tomopress init (offline: resolve, add_sources, collect, topicgen are faked) and workflow files."""

from __future__ import annotations

import sys
import types
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from tomopress import config, init

REPO = Path(__file__).resolve().parent.parent
WORKFLOWS = REPO / ".github" / "workflows"


def _resolved(url: str, ok: bool = True) -> SimpleNamespace:
    host = url.split("//")[-1].split("/")[0]
    return SimpleNamespace(
        input=url, ok=ok, feed=f"https://{host}/feed" if ok else "", name=host.split(".")[0].title() if ok else "",
        site=f"https://{host}/", method="autodiscovery" if ok else "", error="" if ok else "no feed found",
        titles=[f"{host} headline {i}" for i in range(3)] if ok else [], latest=None, items=3 if ok else 0,
        google_news=None)


@pytest.fixture
def fakes(monkeypatch, tmp_path):
    """Replace the network-touching modules with fakes."""
    calls: dict[str, list] = {"resolve": [], "add": [], "collect": 0, "generate": []}

    resolve = types.ModuleType("tomopress.resolve")

    def fake_resolve(url, lang="en", client=None, allow_google_news=True):
        calls["resolve"].append((url, lang))
        return _resolved(url, ok="broken" not in url)

    resolve.resolve = fake_resolve

    sources_cli = types.ModuleType("tomopress.sources_cli")

    def add_sources(entries, path):
        path = Path(path)
        existing = yaml.safe_load(path.read_text()) if path.exists() else None
        have = {e["feed"] for e in existing or []}
        new = []
        for r in entries:
            name = r["name"] if isinstance(r, dict) else r.name
            r = r.get("resolved", r) if isinstance(r, dict) else r
            feed = r["feed"] if isinstance(r, dict) else r.feed
            if feed in have:
                continue
            have.add(feed)
            new.append({"name": name, "feed": feed, "weight": 1.0})
        if new:
            with path.open("a") as f:
                f.write(yaml.safe_dump(new, sort_keys=False))
        calls["add"].append(len(new))
        return [config.slugify(e["name"]) for e in new]

    sources_cli.add_sources = add_sources

    articles = [SimpleNamespace(title=f"Story {i}", source_id="example",
                                published=datetime(2026, 12, 1, i, tzinfo=timezone.utc)) for i in range(20)]
    collect = types.ModuleType("tomopress.collect")

    def collect_main():
        calls["collect"] += 1

    collect.main = collect_main
    store = types.ModuleType("tomopress.store")
    store.load_articles = lambda: articles

    topicgen = types.ModuleType("tomopress.topicgen")

    def generate_topics(subject, language, titles, n=10, client=None, model=None):
        calls["generate"].append((subject, len(titles)))
        return [config.TopicRule(slug="transfers", words=["transfer"]),
                config.TopicRule(slug="everything", words=["the"])]

    topicgen.generate_topics = generate_topics
    topicgen.evaluate = lambda rules, arts, lang: {r.slug: 0 for r in rules}
    topicgen.drop_generic_words = lambda rules, arts, lang: (rules, [])
    topicgen.prune = lambda rules, stats: ([rules[0]], ["everything: matched every headline"])

    def write_topics(path, rules, header=""):
        Path(path).write_text(header + yaml.safe_dump([r.model_dump() for r in rules], sort_keys=False))

    topicgen.write_topics = write_topics

    suggest = types.ModuleType("tomopress.suggest")
    suggest.suggest_sources = lambda subject, language, n=25, client=None, model=None: [
        {"name": "Suggested", "url": "https://suggested.example", "weight": 1.0, "kind": "news",
         "resolved": _resolved("https://suggested.example")},
        {"name": "Dupe", "url": "https://a.example", "weight": 1.0, "kind": "news",
         "resolved": _resolved("https://a.example")}]

    for name, mod in [("resolve", resolve), ("sources_cli", sources_cli), ("collect", collect),
                      ("store", store), ("topicgen", topicgen), ("suggest", suggest)]:
        monkeypatch.setitem(sys.modules, f"tomopress.{name}", mod)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("GITHUB_REPOSITORY", "alice/united-news")
    return calls


def _run(cdir: Path, *flags: str) -> int:
    return init.main(["init", "--config", str(cdir), *flags])


def _load(monkeypatch, cdir: Path) -> config.Config:
    monkeypatch.setenv("TOMOPRESS_CONFIG", str(cdir))
    config.reset()
    return config.load()


def test_flags_write_valid_config(fakes, tmp_path, monkeypatch):
    cdir, report = tmp_path / "config", tmp_path / "report.md"
    rc = _run(cdir, "--name", "United Pulse", "--subject", "Manchester United news",
              "--language", "en", "--sources", "https://a.example, https://b.example\nhttps://broken.example",
              "--pace", "slow", "--tagline", "Every United story.\\nRanked.", "--accent", "#DA291C",
              "--update-hours", "4", "--no-rewrite", "--report", str(report))
    assert rc == 0
    cfg = _load(monkeypatch, cdir)
    assert cfg.site.name == "United Pulse"
    assert cfg.site.pace == "slow" and cfg.site.update_interval_h == 4
    assert cfg.site.rewrite is False
    assert cfg.site.accent.hot == "#da291c"
    assert cfg.site.tagline_lines == ["Every United story.", "Ranked."]
    assert [s.feed for s in cfg.sources] == ["https://a.example/feed", "https://b.example/feed"]
    assert cfg.topics == []
    assert not (cdir / "topics.yml").exists()
    assert "# The name at the top of every page." in (cdir / "site.yml").read_text()
    assert len(fakes["resolve"]) == 3

    text = report.read_text()
    assert "✅ **A**" in text and "autodiscovery" in text
    assert "❌ **https://broken.example**: no feed found" in text
    assert "none (add a Claude key to generate them, or write config/topics.yml)" in text
    assert "https://alice.github.io/united-news/" in text
    assert "https://github.com/alice/united-news/settings/pages" in text
    assert "Add a source" in text
    assert "a.example headline 0" in text  # headlines from the resolver when nothing was collected
    assert fakes["collect"] == 0


def test_refuses_to_overwrite(fakes, tmp_path, capsys):
    cdir = tmp_path / "config"
    assert _run(cdir, "--name", "One", "--subject", "x") == 0
    assert _run(cdir, "--name", "Two", "--subject", "y") == init.EXIT_EXISTS
    assert "already exists" in capsys.readouterr().err
    assert '"One"' in (cdir / "site.yml").read_text()
    assert _run(cdir, "--name", "Two", "--subject", "y", "--force") == 0
    assert '"Two"' in (cdir / "site.yml").read_text()


def test_force_keeps_existing_sources(fakes, tmp_path, monkeypatch):
    cdir = tmp_path / "config"
    _run(cdir, "--name", "S", "--subject", "x", "--sources", "https://a.example")
    _run(cdir, "--name", "S", "--subject", "x", "--sources", "https://a.example, https://c.example", "--force")
    assert [s.feed for s in _load(monkeypatch, cdir).sources] == ["https://a.example/feed", "https://c.example/feed"]


def test_bad_accent_stops_before_writing(fakes, tmp_path):
    cdir = tmp_path / "config"
    assert _run(cdir, "--name", "S", "--subject", "x", "--accent", "red") == 2
    assert not (cdir / "site.yml").exists()


def test_topics_with_key(fakes, tmp_path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    cdir, report = tmp_path / "config", tmp_path / "r.md"
    rc = _run(cdir, "--name", "S", "--subject", "football", "--sources", "https://a.example",
              "--suggest", "5", "--report", str(report))
    assert rc == 0
    assert fakes["collect"] == 1 and fakes["generate"] == [("football", 20)]
    cfg = _load(monkeypatch, cdir)
    assert [t.slug for t in cfg.topics] == ["transfers"]
    assert [s.feed for s in cfg.sources] == ["https://a.example/feed", "https://suggested.example/feed"]
    text = report.read_text()
    assert "**Transfers**" in text and "everything: matched every headline" in text
    assert "_suggested by Claude_" in text
    assert "Story 19" in text  # newest collected headline first


def test_example_tech(tmp_path, monkeypatch):
    cdir = tmp_path / "config"
    assert _run(cdir, "--example", "tech") == 0
    cfg = _load(monkeypatch, cdir)
    assert cfg.site.name == "techpulse" and len(cfg.sources) > 100 and cfg.topics
    assert _run(cdir, "--example", "tech") == 1
    assert _run(cdir, "--example", "nope", "--force") == 2


def test_interactive(fakes, tmp_path, monkeypatch):
    answers = iter(["My Birds", "birdwatching in the UK", "", "https://a.example, https://b.example", "",
                    "slow", "Birds, ranked.", "paper", "#3a7d44", "me@example.com", "n", "n"])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))
    cdir = tmp_path / "config"
    assert _run(cdir, "--interactive") == 0
    cfg = _load(monkeypatch, cdir)
    assert cfg.site.name == "My Birds" and cfg.site.language == "en" and cfg.site.pace == "slow"
    assert cfg.site.contact == "me@example.com" and cfg.site.rewrite is False
    assert cfg.site.theme == "paper" and cfg.site.colours.hot == "#3a7d44"
    assert len(cfg.sources) == 2


def test_no_flags_no_tty(tmp_path, monkeypatch):
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    assert _run(tmp_path / "c") == 2


def test_split_sources():
    assert init.split_sources("a.com, b.com\n c.com,,a.com") == ["a.com", "b.com", "c.com"]


def test_accent_block():
    acc = init.accent_block("DA291C")
    assert acc["hot"] == "#da291c"
    config.Accent(**acc)


@pytest.mark.parametrize("path", sorted(WORKFLOWS.glob("*.yml")), ids=lambda p: p.name)
def test_workflow_parses_and_declares_permissions(path):
    wf = yaml.safe_load(path.read_text())
    assert isinstance(wf, dict) and wf.get("jobs")
    assert True in wf or "on" in wf  # YAML 1.1 reads `on:` as True
    assert "permissions" in wf or all("permissions" in j for j in wf["jobs"].values()), path.name
    assert "pull_request_target" not in (wf.get(True) or wf.get("on") or {})


def test_issue_form_parses():
    form = yaml.safe_load((REPO / ".github" / "ISSUE_TEMPLATE" / "add-source.yml").read_text())
    assert "add-source" in form["labels"]
    ids = {b.get("id") for b in form["body"]}
    assert {"url", "name", "weight", "kind"} <= ids


def test_with_real_add_sources(tmp_path, monkeypatch):
    """The real sources_cli.add_sources writes what init hands it (only resolve is faked)."""
    from tomopress import resolve as real_resolve

    def fake(url, lang="en", client=None, allow_google_news=True):
        ok = "broken" not in url
        return real_resolve.Resolved(input=url, ok=ok, feed=f"{url}/feed" if ok else "",
                                     name=url.split("//")[1].split(".")[0].title() if ok else "",
                                     method="autodiscovery" if ok else "", error="" if ok else "no feed found",
                                     titles=["A real headline"] if ok else [])

    monkeypatch.setattr(real_resolve, "resolve", fake)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    cdir = tmp_path / "config"
    assert _run(cdir, "--name", "S", "--subject", "x",
                "--sources", "https://one.example, https://broken.example, https://two.example") == 0
    cfg = _load(monkeypatch, cdir)
    assert [s.feed for s in cfg.sources] == ["https://one.example/feed", "https://two.example/feed"]
