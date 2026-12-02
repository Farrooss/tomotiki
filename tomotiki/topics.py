"""Per-article topic detection from the article's own text.

Why: sources carry broad default topics (Engadget = google, mobile, microsoft, ...), so tagging
every article with its source's topics put "Apple" on a Warren Buffett obituary. Here topics
come from keyword rules matched against the article's title and summary:

    title match   -> 2 points for that topic
    summary match -> 1 point
    a topic is kept for the article at >= MIN_POINTS (so one title hit, or two summary hits)

Fallback: if no rule fires, a *specialist* source's topics (sources with at most
SPECIALIST_MAX topics, e.g. Phoronix = open-source) are used; broad sources give nothing.

Story topics (cluster.build_story) = topics found in at least STORY_SHARE of the story's
articles, most common first, max 3.

Rules are plain regexes so they are easy to read, test and extend. Case-sensitive patterns
(acronyms like AI, EV, Arm) are listed separately from case-insensitive ones.
"""

from __future__ import annotations

import re
from collections import Counter

from .models import Article

MIN_POINTS = 2
SPECIALIST_MAX = 2
STORY_SHARE = 0.3
MAX_TOPICS = 3

# slug -> (case-insensitive words/phrases, case-sensitive words)
RULES: dict[str, tuple[list[str], list[str]]] = {
    "ai": ([
        r"artificial intelligence", r"machine learning", r"generative", r"chatbots?", r"chatgpt",
        r"openai", r"anthropic", r"claude", r"gemini", r"copilot", r"deepmind", r"mistral", r"llms?",
        r"large language models?", r"gpt-?\d", r"grok", r"xai", r"llama", r"perplexity",
        r"superintelligence", r"agi", r"ai agents?", r"agentic", r"open-weight", r"frontier models?",
        r"neural", r"intelligence explosion", r"hugging ?face", r"sora", r"midjourney",
    ], [r"AI", r"A\.I\."]),
    "chips": ([
        r"nvidia", r"chips?", r"chipmakers?", r"semiconductors?", r"tsmc", r"intel", r"amd",
        r"qualcomm", r"gpus?", r"processors?", r"foundry", r"asml", r"wafers?", r"hbm", r"broadcom",
        r"sk hynix", r"micron", r"export controls?", r"jensen huang", r"cpus?", r"socs?",
    ], [r"Arm"]),
    "security": ([
        r"security", r"cyber\w*", r"hack(?:ed|er|ers|ing|s)?", r"breach(?:es|ed)?", r"ransomware",
        r"malware", r"vulnerabilit(?:y|ies)", r"exploit(?:s|ed)?", r"zero-days?", r"phishing",
        r"encrypt(?:ion|ed)?", r"cryptograph\w*", r"post-quantum", r"cisa", r"nsa", r"spyware",
        r"passwords?", r"data leaks?", r"surveillance", r"espionage", r"spying", r"smuggl\w*",
    ], []),
    "policy": ([
        r"congress\w*", r"senate", r"senators?", r"lawmakers?", r"regulators?", r"regulat\w+", r"ftc",
        r"fcc", r"doj", r"antitrust", r"european commission", r"lawsuits?", r"sued", r"sues",
        r"courts?", r"judges?", r"legislation", r"white house", r"trump", r"administration",
        r"government", r"ministry", r"testif\w+", r"tariffs?", r"sanctions?", r"gdpr",
        r"digital markets act", r"bans?", r"banned", r"watchdog", r"national emergency",
        r"moratorium", r"house (?:panel|committee|foreign affairs)", r"commerce secretary",
    ], [r"EU", r"DMA", r"Rep\.", r"Sen\."]),
    "business": ([
        r"earnings", r"revenue", r"profits?", r"ipo", r"acquisitions?", r"acquires?", r"acquired",
        r"mergers?", r"funding", r"raises \$?[\d.]+", r"valuation", r"valued at", r"lay(?:s)? off",
        r"layoffs?", r"cuts? \d+%", r"steps? down", r"stock", r"shares", r"investors?",
        r"series [a-f]\b", r"seed round", r"quarterly", r"outlook", r"estimates", r"billion",
        r"\$[\d.]+ ?(?:bn|billion|m|million)", r"workforce", r"unions?", r"bonuses",
    ], [r"CEO"]),
    "apple": ([
        r"apple", r"iphones?", r"ipads?", r"macs?", r"macbooks?", r"macos", r"ios \d+", r"vision pro",
        r"airpods", r"tim cook", r"app store", r"apple watch", r"siri",
    ], [r"iOS"]),
    "google": ([
        r"google", r"alphabet", r"android", r"pixel", r"gemini", r"youtube", r"chrome(?:os|book)?",
        r"deepmind", r"sundar pichai", r"waymo",
    ], []),
    "microsoft": ([
        r"microsoft", r"windows", r"azure", r"xbox", r"copilot", r"satya nadella", r"office 365",
        r"linkedin", r"bing",
    ], []),
    "open-source": ([
        r"open[- ]source", r"linux", r"kernel", r"github", r"open-weight", r"mesa", r"gnome", r"kde",
        r"debian", r"ubuntu", r"fedora", r"arch linux", r"mozilla", r"firefox", r"apache",
        r"rust (?:language|compiler|project)", r"python \d", r"postgres\w*", r"duckdb",
    ], []),
    "mobile": ([
        r"smartphones?", r"phones?", r"iphones?", r"android", r"pixel \d+", r"galaxy", r"foldables?",
        r"5g", r"carriers?", r"tablets?", r"wearables?", r"smartwatch(?:es)?", r"kindle",
    ], []),
    "cloud": ([
        r"cloud", r"aws", r"amazon web services", r"azure", r"data ?cent(?:er|re)s?", r"outages?",
        r"kubernetes", r"servers?", r"cloudflare", r"snowflake", r"coreweave", r"hyperscalers?",
        r"compute capacity", r"re:invent", r"bedrock", r"tpus?",
    ], []),
    "gaming": ([
        r"video ?games?", r"games? (?:studio|developer|publisher)s?", r"gaming", r"gamers?", r"xbox", r"playstation", r"nintendo", r"steam (?:deck|store|machine)",
        r"valve", r"twitch", r"esports", r"gta", r"rockstar", r"epic games", r"roblox",
        r"consoles?", r"steam machine", r"switch 2",
    ], []),
    "science": ([
        r"scientists?", r"researchers?", r"study", r"physics", r"biology", r"climate", r"quantum",
        r"medical", r"medicine", r"drugs?", r"crispr", r"genom\w*", r"fda", r"epa", r"scientific",
        r"lab(?:oratory)?", r"fusion",
    ], []),
    "space": ([
        r"spacex", r"nasa", r"rockets?", r"satellites?", r"starlink", r"orbit\w*", r"blue origin",
        r"moon", r"lunar", r"mars", r"astronauts?", r"spacecraft", r"iss",
    ], []),
    "ev": ([
        r"electric vehicles?", r"electric cars?", r"tesla", r"rivian", r"lucid", r"byd",
        r"batter(?:y|ies)", r"charging", r"self-driving", r"driverless", r"robotaxis?",
        r"autonomous (?:vehicles?|cars?|driving)", r"waymo", r"zoox",
    ], [r"EVs?"]),
    "social": ([
        r"meta", r"facebook", r"instagram", r"whatsapp", r"threads", r"tiktok", r"twitter",
        r"bluesky", r"reddit", r"snap(?:chat)?", r"social media", r"social network\w*", r"discord",
        r"influencers?", r"creators?", r"mark zuckerberg", r"elon musk's x",
    ], []),
    "crypto": ([
        r"crypto", r"cryptocurrenc(?:y|ies)", r"bitcoin", r"ethereum", r"blockchain",
        r"stablecoins?", r"coinbase", r"binance", r"defi", r"nfts?", r"ripple", r"xrp", r"solana",
    ], []),
}


def _compile(words: list[str], flags: int) -> re.Pattern | None:
    if not words:
        return None
    return re.compile(r"(?<![\w-])(?:" + "|".join(words) + r")(?![\w-])", flags)


PATTERNS: dict[str, tuple[re.Pattern | None, re.Pattern | None]] = {
    slug: (_compile(ci, re.IGNORECASE), _compile(cs, 0)) for slug, (ci, cs) in RULES.items()
}


def _hits(text: str, slug: str) -> bool:
    ci, cs = PATTERNS[slug]
    return bool((ci and ci.search(text)) or (cs and cs.search(text)))


def topic_points(title: str, summary: str = "") -> dict[str, int]:
    """Points per topic for one article's text (title hit = 2, summary hit = 1)."""
    points: dict[str, int] = {}
    for slug in RULES:
        p = (2 if _hits(title, slug) else 0) + (1 if summary and _hits(summary, slug) else 0)
        if p:
            points[slug] = p
    return points


def detect(article: Article) -> list[str]:
    """Topics for one article, strongest first (max MAX_TOPICS)."""
    points = topic_points(article.title, article.summary)
    found = [t for t, p in sorted(points.items(), key=lambda kv: -kv[1]) if p >= MIN_POINTS]
    if not found and len(article.topics) <= SPECIALIST_MAX:
        found = list(article.topics)  # specialist source fallback (e.g. Phoronix -> open-source)
    return found[:MAX_TOPICS]


def story_topics(members: list[Article]) -> list[str]:
    """Topics shared by at least STORY_SHARE of a story's articles, most common first."""
    counts: Counter[str] = Counter()
    for a in members:
        counts.update(detect(a))
    if not counts:
        return []
    need = max(1, round(STORY_SHARE * len(members)))
    ranked = [t for t, n in counts.most_common() if n >= need]
    return ranked[:MAX_TOPICS] or [counts.most_common(1)[0][0]]
