"""HTTP for the collectors: polite, cached robots.txt checks, retries, JSON and text.

Every request names the board in its User-Agent and honours the host's robots.txt. A host whose
robots.txt forbids our path is skipped and reported, never worked around.
"""
from __future__ import annotations

import gzip
import json
import threading
import time
import urllib.error
import urllib.request
import urllib.robotparser
from urllib.parse import urlsplit

USER_AGENT = "tomotiki-jobs/0.1 (+https://jobs.tomotiki.app/about/)"
ROBOTS_AGENT = "tomotiki-jobs"

# Discovery probes thousands of guessed addresses, so it turns retries off and shortens waits.
RETRIES = 2
TIMEOUT = 30.0

_robots: dict[str, urllib.robotparser.RobotFileParser | None] = {}
_robots_lock = threading.Lock()


class Blocked(Exception):
    """robots.txt forbids this URL for our agent."""


class NotFound(Exception):
    """The board does not exist (404/410)."""


def _fetch(url: str, timeout: float) -> tuple[int, bytes]:
    req = urllib.request.Request(url, headers={
        "User-Agent": USER_AGENT,
        "Accept": "application/json, application/xml;q=0.9, */*;q=0.5",
        "Accept-Encoding": "gzip",
    })
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            body = r.read()
            if r.headers.get("Content-Encoding") == "gzip":
                body = gzip.decompress(body)
            return r.status, body
    except urllib.error.HTTPError as e:
        return e.code, b""


def _robots_for(url: str) -> urllib.robotparser.RobotFileParser | None:
    parts = urlsplit(url)
    host = f"{parts.scheme}://{parts.netloc}"
    with _robots_lock:
        if host in _robots:
            return _robots[host]
    rp: urllib.robotparser.RobotFileParser | None = urllib.robotparser.RobotFileParser()
    try:
        status, body = _fetch(host + "/robots.txt", min(15, TIMEOUT))
    except Exception:
        status, body = 0, b""
    if status == 200 and body:
        rp.parse(body.decode("utf-8", "replace").splitlines())
    elif status in (401, 403):
        rp.disallow_all = True  # the convention urllib uses for "robots.txt is forbidden"
    else:
        rp = None  # no robots.txt (404) or unreachable: nothing forbids us
    with _robots_lock:
        _robots[host] = rp
    return rp


def allowed(url: str) -> bool:
    rp = _robots_for(url)
    return True if rp is None else rp.can_fetch(ROBOTS_AGENT, url)


def get(url: str, timeout: float | None = None, retries: int | None = None) -> bytes:
    timeout = TIMEOUT if timeout is None else timeout
    retries = RETRIES if retries is None else retries
    if not allowed(url):
        raise Blocked(url)
    last: Exception | None = None
    for attempt in range(retries + 1):
        try:
            status, body = _fetch(url, timeout)
        except Exception as e:  # network error: retry
            last = e
        else:
            if status == 200:
                return body
            if status in (404, 410):
                raise NotFound(url)
            last = RuntimeError(f"HTTP {status} for {url}")
            if status not in (429, 500, 502, 503, 504):
                break
        time.sleep(2 * (attempt + 1))
    raise last or RuntimeError(url)


def get_json(url: str, timeout: float | None = None):
    return json.loads(get(url, timeout).decode("utf-8", "replace"))
