"""Plain rules that turn a raw posting into a job: category, seniority, job type, workplace,
salary, clean HTML and a short excerpt. Every rule is a keyword or a pattern, so the same posting
always gets the same labels. No AI is used anywhere."""
from __future__ import annotations

import hashlib
import html
import re
import unicodedata
from email.utils import parsedate_to_datetime
from datetime import datetime, timezone
from html.parser import HTMLParser

from . import geo

# ---------- text helpers ----------

def slugify(s: str, max_len: int = 60) -> str:
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode()
    s = re.sub(r"[^a-zA-Z0-9]+", "-", s).strip("-").lower()
    return s[:max_len].rstrip("-") or "x"


def short_hash(*parts: str, n: int = 6) -> str:
    return hashlib.sha1("|".join(parts).encode()).hexdigest()[:n]


def parse_date(v) -> datetime | None:
    if not v:
        return None
    if isinstance(v, (int, float)):
        return datetime.fromtimestamp(v / (1000 if v > 1e11 else 1), tz=timezone.utc)
    s = str(v).strip().replace("Z", "+00:00")
    for fmt in (None, "%Y-%m-%d", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S"):
        try:
            d = datetime.fromisoformat(s) if fmt is None else datetime.strptime(s[:19], fmt)
        except ValueError:
            continue
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    try:  # RSS style: "Fri, 11 Dec 2026 09:30:00 +0100"
        d = parsedate_to_datetime(str(v).strip())
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError, IndexError):
        return None


# ---------- HTML ----------

ALLOWED = {"p", "br", "ul", "ol", "li", "strong", "b", "em", "i", "h3", "h4", "a", "blockquote", "code", "pre", "hr"}
HEADINGS = {"h1": "h3", "h2": "h3", "h3": "h3", "h4": "h4", "h5": "h4", "h6": "h4"}
DROP_CONTENT = {"script", "style", "iframe", "noscript", "svg", "form", "button", "img", "video", "object", "template"}


class _Sanitizer(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self.stack: list[str] = []
        self.drop = 0

    def handle_starttag(self, tag, attrs):
        if tag in DROP_CONTENT:
            self.drop += 1
            return
        if self.drop:
            return
        tag = HEADINGS.get(tag, tag)
        if tag == "div" or tag == "section":
            tag = "p"
        if tag not in ALLOWED:
            return
        if tag in ("br", "hr"):
            self.out.append(f"<{tag}>")
            return
        if tag == "a":
            href = dict(attrs).get("href") or ""
            if not re.match(r"^(https?://|mailto:)", href, re.I):
                return
            self.out.append(f'<a href="{html.escape(href, quote=True)}" rel="nofollow noopener" target="_blank">')
        else:
            self.out.append(f"<{tag}>")
        self.stack.append(tag)

    def handle_endtag(self, tag):
        if tag in DROP_CONTENT:
            self.drop = max(0, self.drop - 1)
            return
        if self.drop:
            return
        tag = HEADINGS.get(tag, tag)
        if tag in ("div", "section"):
            tag = "p"
        if tag in self.stack:
            while self.stack:
                t = self.stack.pop()
                self.out.append(f"</{t}>")
                if t == tag:
                    break

    def handle_data(self, data):
        if not self.drop:
            self.out.append(html.escape(data, quote=False))

    def result(self) -> str:
        while self.stack:
            self.out.append(f"</{self.stack.pop()}>")
        s = "".join(self.out)
        s = re.sub(r"<p>\s*(?:&nbsp;|\xa0|<br>)*\s*</p>", "", s)
        s = re.sub(r"(<br>\s*){3,}", "<br><br>", s)
        s = re.sub(r"<(strong|b|em|i)>\s*</\1>", "", s)
        return s.strip()


def sanitize_html(raw: str) -> str:
    p = _Sanitizer()
    try:
        p.feed(raw or "")
        p.close()
    except Exception:
        return f"<p>{html.escape(strip_tags(raw))}</p>"
    return p.result()


def strip_tags(raw: str) -> str:
    s = re.sub(r"<(br|/p|/li|/h\d|/div)[^>]*>", "\n", raw or "", flags=re.I)
    s = re.sub(r"<[^>]+>", " ", s)
    s = html.unescape(s).replace("\xa0", " ")
    return re.sub(r"[ \t]+", " ", re.sub(r"\n\s*\n+", "\n", s)).strip()


def excerpt(text: str, n: int = 220) -> str:
    t = " ".join(text.split())
    # skip a leading "About us" boilerplate line if it is short
    if len(t) <= n:
        return t
    cut = t[:n].rsplit(" ", 1)[0]
    return cut.rstrip(",.;:-") + "…"


# ---------- labels ----------

SENIORITY = [  # (label, title pattern), first match wins
    ("Intern", r"\b(intern|internship|co-?op|placement|stagiaire|praktikum|trainee|apprentice)\b"),
    ("Executive", r"\b(chief|cto|ceo|cfo|coo|cmo|vp|vice president|svp|evp|president|head of studio|general manager|studio head|game director|creative director)\b"),
    ("Director", r"\b(director|head of)\b"),
    ("Principal", r"\b(principal|distinguished|fellow|staff)\b"),
    ("Lead", r"\b(lead|leader|manager|supervisor|team lead|tech lead)\b"),
    ("Senior", r"\b(senior|sr\.?|snr|expert|iii|iv)\b"),
    ("Junior", r"\b(junior|jr\.?|entry[- ]level|graduate|associate|i)\b"),
]
SENIORITY_ORDER = ["Intern", "Junior", "Mid", "Senior", "Lead", "Principal", "Director", "Executive"]
_SEN = [(lbl, re.compile(p, re.I)) for lbl, p in SENIORITY]


def seniority(title: str, hint: str | None = None) -> str:
    for lbl, rx in _SEN:
        if rx.search(title):
            if lbl == "Junior" and re.search(r"\bi\b", title, re.I) and not re.search(r"\b(level|engineer|artist|designer|developer|tester|analyst|programmer) i\b", title, re.I):
                continue
            return lbl
    h = (hint or "").lower()
    for key, lbl in (("intern", "Intern"), ("entry", "Junior"), ("associate", "Junior"), ("junior", "Junior"),
                     ("mid", "Mid"), ("senior", "Senior"), ("director", "Director"), ("executive", "Executive")):
        if key in h:
            return lbl
    return "Mid"


JOB_TYPES = ["Full-time", "Part-time", "Contract", "Temporary", "Internship"]


def job_type(employment: str | None, title: str) -> str:
    e = (employment or "").lower().replace("_", " ").replace("-", " ")
    t = title.lower()
    if re.search(r"\b(intern|internship|co-?op|stagiaire|praktikum)\b", t) or "intern" in e:
        return "Internship"
    if re.search(r"\b(contract|contractor|freelance|freelancer)\b", t) or any(k in e for k in ("contract", "freelance", "contractor")):
        return "Contract"
    if re.search(r"\b(temporary|temp|fixed[- ]term|seasonal|maternity|parental leave cover)\b", t) or any(k in e for k in ("temporary", "fixed term", "seasonal")):
        return "Temporary"
    if "part" in e or re.search(r"\bpart[- ]time\b", t):
        return "Part-time"
    return "Full-time"


def category(title: str, department: str, rules: list[dict]) -> str:
    """rules: [{name, title: [regex...], department: [regex...]}] in priority order."""
    for r in rules:
        for p in r.get("title", []):
            if re.search(p, title, re.I):
                return r["name"]
    for r in rules:
        for p in r.get("department", []):
            if department and re.search(p, department, re.I):
                return r["name"]
    return "Other"


# ---------- salary ----------

SYMBOLS = {"$": "USD", "£": "GBP", "€": "EUR", "¥": "JPY", "₹": "INR", "₩": "KRW", "kr": "SEK", "zł": "PLN"}
CODES = {"USD", "CAD", "GBP", "EUR", "AUD", "NZD", "SEK", "NOK", "DKK", "CHF", "PLN", "JPY", "INR", "SGD", "BRL", "MXN", "CZK", "KRW", "HKD"}
_NUM = r"(\d{1,3}(?:[,.  ]\d{3})+|\d+(?:\.\d+)?)\s*([kK])?"
_CUR = r"(US\$|CA\$|C\$|A\$|AU\$|NZ\$|\$|£|€|USD|CAD|GBP|EUR|AUD|NZD|SEK|NOK|DKK|CHF|PLN|SGD|JPY|INR|BRL|MXN|CZK)"
SALARY_RE = re.compile(
    _CUR + r"\s?" + _NUM + r"\s*(?:" + _CUR + r")?\s*(?:-|–|—|to|and|&mdash;)\s*" + _CUR + r"?\s?" + _NUM + r"\s*" + _CUR + r"?"
    r"(?:\s*(?:per|/|an|a)\s*(hour|hr|year|yr|annum|month|mo|day|week))?",
    re.I,
)
CUR_PREFIX = {"US$": "USD", "CA$": "CAD", "C$": "CAD", "A$": "AUD", "AU$": "AUD", "NZ$": "NZD"}


def _num(s: str, k: str | None) -> float:
    s = s.replace(" ", "").replace(" ", "")
    if re.fullmatch(r"\d{1,3}([,.]\d{3})+", s):
        s = re.sub(r"[,.]", "", s)
    v = float(s.replace(",", ""))
    return v * 1000 if k else v


def _interval(word: str | None, lo: float) -> str:
    w = (word or "").lower()
    if w in ("hour", "hr"):
        return "hour"
    if w in ("month", "mo"):
        return "month"
    if w == "day":
        return "day"
    if w == "week":
        return "week"
    if w in ("year", "yr", "annum"):
        return "year"
    return "hour" if lo < 300 else ("month" if lo < 15000 else "year")


def parse_salary_text(text: str) -> dict | None:
    for m in SALARY_RE.finditer(text or ""):
        c1, n1, k1, c2, c3, n2, k2, c4, per = m.groups()
        cur_raw = next((c for c in (c1, c2, c3, c4) if c and c != "$"), c1) or "$"
        cur = CUR_PREFIX.get(cur_raw.upper(), SYMBOLS.get(cur_raw, cur_raw.upper()))
        if cur == "$":
            cur = "USD"
        try:
            lo, hi = _num(n1, k1 or k2), _num(n2, k2 or k1)
        except ValueError:
            continue
        if lo <= 0 or hi < lo or hi > lo * 4:
            continue
        iv = _interval(per, lo)
        if iv == "year" and lo < 10000:
            continue
        return {"min": lo, "max": hi, "currency": cur if cur in CODES else "USD", "interval": iv, "from": "text"}
    return None


def norm_salary(s: dict | None) -> dict | None:
    if not s:
        return None
    try:
        lo = float(s.get("min") or s.get("max"))
        hi = float(s.get("max") or s.get("min"))
    except (TypeError, ValueError):
        return None
    if lo <= 0:
        return None
    iv = str(s.get("interval") or "").lower()
    iv = ("hour" if "hour" in iv else "month" if "month" in iv else "week" if "week" in iv
          else "day" if "day" in iv else "year" if iv else _interval(None, lo))
    return {"min": lo, "max": max(lo, hi), "currency": (s.get("currency") or "USD").upper()[:3],
            "interval": iv, "from": s.get("from", "feed")}


HOURS = {"hour": 2080, "day": 260, "week": 52, "month": 12, "year": 1}


def yearly(s: dict) -> tuple[float, float]:
    f = HOURS.get(s["interval"], 1)
    return s["min"] * f, s["max"] * f


def fmt_money(v: float, cur: str) -> str:
    sym = {"USD": "$", "GBP": "£", "EUR": "€", "CAD": "CA$", "AUD": "A$", "NZD": "NZ$", "JPY": "¥", "INR": "₹"}.get(cur)
    if v >= 1000:
        s = f"{v/1000:.0f}k" if v % 1000 < 50 or v >= 100000 else f"{v/1000:.1f}k"
    else:
        s = f"{v:.0f}" if v == int(v) else f"{v:.2f}"
    return f"{sym}{s}" if sym else f"{s} {cur}"


def salary_label(s: dict | None) -> str:
    if not s:
        return ""
    per = {"year": "/yr", "hour": "/hr", "month": "/mo", "week": "/wk", "day": "/day"}[s["interval"]]
    if s["min"] == s["max"]:
        return f"{fmt_money(s['min'], s['currency'])}{per}"
    lo, hi = fmt_money(s["min"], s["currency"]), fmt_money(s["max"], s["currency"])
    if s["currency"] not in ("USD", "GBP", "EUR", "CAD", "AUD", "NZD", "JPY", "INR"):
        lo = lo.replace(f" {s['currency']}", "")
    return f"{lo}–{hi}{per}"


# ---------- tags (skills and engines, by keyword) ----------

# Platform tags describe what the team ships, and company boilerplate ("we make games for PC,
# console and mobile") names every platform, so these come only from the title or department.
PLATFORM_TAGS = {"PlayStation", "Xbox", "Nintendo Switch", "Mobile", "VR/XR", "Multiplayer", "Live service"}
# Skill tags are read from the description only for hands-on disciplines. For a recruiter, a
# marketer or a manager the description's "Python" is the team's stack, not the job's skill.
SKILL_CATEGORIES = {"Engineering", "Art & Animation", "Design", "Audio", "QA & Testing", "Data & Analytics"}


def tags(title: str, text: str, vocab: dict[str, str], category: str | None = None, department: str = "") -> list[str]:
    head = f"{title}\n{department}"
    body = text if category is None or category in SKILL_CATEGORIES else ""
    found = []
    for name, pattern in vocab.items():
        if re.search(pattern, head, re.I) or (name not in PLATFORM_TAGS and body and re.search(pattern, body, re.I)):
            found.append(name)
    return found[:8]


# ---------- locations ----------

# Parts of a location that some boards fill with placeholders ("BLANK,BLANK,Multiple Locations").
_PLACEHOLDER = re.compile(r"^(blank|n/?a|tbd|tba|null|none|undefined|unknown|not specified|-+|\?+|\.+)$", re.I)


def clean_location(s: str) -> str:
    """Drop placeholder parts and repeats from a location string; "" when nothing real is left."""
    parts = []
    for part in re.split(r"\s*,\s*", (s or "").strip()):
        part = part.strip(" ;|/")
        if not part or _PLACEHOLDER.match(part):
            continue
        if parts and parts[-1].lower() == part.lower():
            continue
        parts.append(part)
    return ", ".join(parts)


def workplace(raw_wp: str | None, locations: list[str], text: str) -> str:
    loc = " ".join(locations)
    if raw_wp == "onsite" and geo.REMOTE_RE.search(loc) and not geo.HYBRID_RE.search(loc):
        return "remote"  # the feed's default says on-site but the location itself says remote
    if raw_wp in ("remote", "hybrid", "onsite"):
        return raw_wp
    if geo.REMOTE_RE.search(loc):
        return "hybrid" if geo.HYBRID_RE.search(loc) else "remote"
    if geo.HYBRID_RE.search(loc):
        return "hybrid"
    return _workplace_from_text(text)


_NEG = re.compile(r"\b(not|no|isn't|is not|non)\b[^.]{0,30}$", re.I)


def _workplace_from_text(text: str) -> str:
    """What the posting itself says, ignoring "not open to fully remote" and the like."""
    t = text[-6000:] + " " + text[:6000] if len(text) > 12000 else text
    if re.search(r"\b(this|the) (role|position|job) is (a )?hybrid\b|\bhybrid (role|position|schedule|work(ing)? model)\b", t, re.I):
        return "hybrid"
    for m in re.finditer(r"\b(this (role|position|job) is (fully |100% )?remote|100% remote|fully remote|remote[- ]first)\b", t, re.I):
        if not _NEG.search(t[max(0, m.start() - 40):m.start()]):
            return "remote"
    if re.search(r"\bhybrid\b", t[:3000], re.I):
        return "hybrid"
    return "onsite"
