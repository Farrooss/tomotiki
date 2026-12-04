"""Suggest sources for a subject: Claude proposes outlets, resolve.py verifies each one.

Claude is good at naming outlets but cannot know whether a site has a working feed
today, so nothing it says is trusted: every candidate homepage goes through
resolve.resolve(), and only candidates that end in a feed with entries are returned.
Unverified feeds never reach sources.yml (see sources_cli.add_sources).

Request shape follows rewrite.py: anthropic SDK, `client.messages.parse` with a Pydantic
output model, effort "low", model from env TOMOPRESS_MODEL, else site.yml `model`, else
claude-haiku-5-5. The caller may pass a client (tests pass a fake).
"""

from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor
from typing import Literal

import httpx
from pydantic import BaseModel

from . import config
from .resolve import Resolved, make_client as make_http_client, resolve
from .rewrite import DEFAULT_MODEL, LANGUAGE_NAMES, has_api_key

MAX_TOKENS = 8000
WORKERS = 8

SYSTEM_PROMPT = """\
You help set up an automated news front page. Given its subject and language, list real, \
currently active outlets that publish news or analysis about that subject, written in that \
language: major news sites with a relevant section, specialist trade publications, and a few \
respected independent blogs or newsletters.

For each outlet return:
- name: its usual display name
- url: the homepage, or the section page for the subject if a general outlet has one \
(e.g. https://www.example.com/technology/). Real URLs only; never guess a URL you are unsure of.
- why: one short sentence on what it adds for this subject
- weight: 0.5 (small blog or company blog) to 3.0 (wire service or major outlet)
- kind: "news" for newsrooms and trade publications, "blog" for personal blogs and newsletters

Prefer outlets that publish several times a week and offer an RSS feed. No aggregators, \
no social media accounts, no paywalled-only sites without public headlines, no duplicates."""


class SuggestError(Exception):
    """Suggestions are unavailable (no API key, API error). Message is for the site owner."""


class Candidate(BaseModel):
    name: str
    url: str
    why: str
    weight: float
    kind: Literal["news", "blog"]


class Candidates(BaseModel):
    sources: list[Candidate]


def _model(model: str | None) -> str:
    if model:
        return model
    if os.environ.get("TOMOPRESS_MODEL"):
        return os.environ["TOMOPRESS_MODEL"]
    try:
        return config.load().site.model or DEFAULT_MODEL
    except config.ConfigError:  # during init there may be no site.yml yet
        return DEFAULT_MODEL


def ask_claude(subject: str, language: str, n: int, client, model: str) -> list[Candidate]:
    """One structured-output request for n candidate outlets."""
    import anthropic

    lang_name = LANGUAGE_NAMES.get(language.split("-")[0].lower(), language)
    user = f"Subject: {subject}\nLanguage: {lang_name} ({language})\nList {n} outlets."
    try:
        resp = client.messages.parse(
            model=model,
            max_tokens=MAX_TOKENS,
            system=SYSTEM_PROMPT,
            messages=[{"role": "user", "content": user}],
            output_format=Candidates,
            output_config={"effort": "low"},
        )
    except anthropic.APIError as e:
        raise SuggestError(f"the Claude API request failed: {e}") from e
    if resp.stop_reason == "refusal" or getattr(resp, "parsed_output", None) is None:
        raise SuggestError(f"Claude returned no suggestions (stop_reason={resp.stop_reason})")
    return resp.parsed_output.sources[: n]


def suggest_sources(subject: str, language: str, n: int = 25, client=None, model: str | None = None,
                    http: httpx.Client | None = None, allow_google_news: bool = True) -> list[dict]:
    """Candidate outlets for the subject whose feeds were verified just now.

    Returns dicts: {name, url, why, weight, kind, resolved: Resolved}, deduplicated by feed.
    `client` is an anthropic client (default: one built from ANTHROPIC_API_KEY); `http`
    an httpx client for resolving (default: our own).
    """
    if client is None:
        if not has_api_key():
            raise SuggestError("ANTHROPIC_API_KEY is not set. Suggestions need a Claude API key; "
                               "add sources by hand with `tomopress add-source URL` instead.")
        from .rewrite import make_client

        client = make_client()
    candidates = ask_claude(subject, language, n, client, _model(model))

    own = http is None
    http = http or make_http_client()
    try:
        with ThreadPoolExecutor(max_workers=WORKERS) as pool:
            results: list[Resolved] = list(pool.map(
                lambda c: resolve(c.url, language, http, allow_google_news=allow_google_news), candidates))
    finally:
        if own:
            http.close()

    out, seen = [], set()
    for c, r in zip(candidates, results):
        key = r.feed.rstrip("/").lower()
        if not r.ok or key in seen:
            continue
        seen.add(key)
        out.append({"name": c.name.strip() or r.name, "url": c.url, "why": c.why,
                    "weight": round(min(max(c.weight, 0.5), 3.0), 1), "kind": c.kind, "resolved": r})
    return out
