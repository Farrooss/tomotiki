"""Turn free-text job locations ("Montréal, QC", "Remote - US", "London, England, United Kingdom")
into countries and regions with plain lookup tables. No geocoding service, no guessing models."""
from __future__ import annotations

import re
import unicodedata

COUNTRIES = {
    # name: (region, aliases)
    "United States": ("North America", ["usa", "us", "u.s.", "u.s.a.", "united states of america", "america"]),
    "Canada": ("North America", ["ca", "can"]),
    "Mexico": ("Latin America", ["mx"]),
    "Brazil": ("Latin America", ["br", "brasil"]),
    "Argentina": ("Latin America", ["ar"]),
    "Chile": ("Latin America", ["cl"]),
    "Colombia": ("Latin America", ["co"]),
    "Uruguay": ("Latin America", ["uy"]),
    "Costa Rica": ("Latin America", []),
    "Peru": ("Latin America", []),
    "United Kingdom": ("Europe", ["uk", "u.k.", "gb", "great britain", "england", "scotland", "wales", "northern ireland", "britain"]),
    "Ireland": ("Europe", ["ie", "republic of ireland"]),
    "France": ("Europe", ["fr"]),
    "Germany": ("Europe", ["de", "deutschland"]),
    "Netherlands": ("Europe", ["nl", "the netherlands", "holland"]),
    "Belgium": ("Europe", ["be"]),
    "Luxembourg": ("Europe", ["lu"]),
    "Switzerland": ("Europe", ["ch"]),
    "Austria": ("Europe", ["at"]),
    "Spain": ("Europe", ["es", "españa"]),
    "Portugal": ("Europe", ["pt"]),
    "Italy": ("Europe", ["it", "italia"]),
    "Sweden": ("Europe", ["se", "sverige"]),
    "Norway": ("Europe", ["no", "norge"]),
    "Denmark": ("Europe", ["dk", "danmark"]),
    "Finland": ("Europe", ["fi", "suomi"]),
    "Iceland": ("Europe", ["is"]),
    "Poland": ("Europe", ["pl", "polska"]),
    "Czechia": ("Europe", ["cz", "czech republic"]),
    "Slovakia": ("Europe", ["sk"]),
    "Hungary": ("Europe", ["hu"]),
    "Romania": ("Europe", ["ro"]),
    "Bulgaria": ("Europe", ["bg"]),
    "Serbia": ("Europe", ["rs"]),
    "Croatia": ("Europe", ["hr"]),
    "Slovenia": ("Europe", ["si"]),
    "Greece": ("Europe", ["gr"]),
    "Cyprus": ("Europe", ["cy"]),
    "Malta": ("Europe", ["mt"]),
    "Estonia": ("Europe", ["ee"]),
    "Latvia": ("Europe", ["lv"]),
    "Lithuania": ("Europe", ["lt"]),
    "Ukraine": ("Europe", ["ua"]),
    "Turkey": ("Europe", ["tr", "türkiye", "turkiye"]),
    "Israel": ("Middle East & Africa", ["il"]),
    "United Arab Emirates": ("Middle East & Africa", ["uae", "ae"]),
    "Saudi Arabia": ("Middle East & Africa", ["ksa", "sa"]),
    "Kuwait": ("Middle East & Africa", ["kw"]),
    "Qatar": ("Middle East & Africa", ["qa"]),
    "Bahrain": ("Middle East & Africa", ["bh"]),
    "Jordan": ("Middle East & Africa", ["jo"]),
    "Egypt": ("Middle East & Africa", ["eg"]),
    "South Africa": ("Middle East & Africa", ["za"]),
    "Nigeria": ("Middle East & Africa", ["ng"]),
    "Kenya": ("Middle East & Africa", ["ke"]),
    "Morocco": ("Middle East & Africa", ["ma"]),
    "India": ("Asia Pacific", ["in"]),
    "Pakistan": ("Asia Pacific", ["pk"]),
    "China": ("Asia Pacific", ["cn", "prc"]),
    "Hong Kong": ("Asia Pacific", ["hk"]),
    "Taiwan": ("Asia Pacific", ["tw"]),
    "Japan": ("Asia Pacific", ["jp"]),
    "South Korea": ("Asia Pacific", ["kr", "korea", "republic of korea"]),
    "Singapore": ("Asia Pacific", ["sg"]),
    "Malaysia": ("Asia Pacific", ["my"]),
    "Thailand": ("Asia Pacific", ["th"]),
    "Vietnam": ("Asia Pacific", ["vn", "viet nam"]),
    "Philippines": ("Asia Pacific", ["ph"]),
    "Indonesia": ("Asia Pacific", ["id"]),
    "Australia": ("Asia Pacific", ["au"]),
    "New Zealand": ("Asia Pacific", ["nz"]),
}

US_STATES = {
    "al": "alabama", "ak": "alaska", "az": "arizona", "ar": "arkansas", "ca": "california", "co": "colorado",
    "ct": "connecticut", "de": "delaware", "fl": "florida", "ga": "georgia", "hi": "hawaii", "id": "idaho",
    "il": "illinois", "in": "indiana", "ia": "iowa", "ks": "kansas", "ky": "kentucky", "la": "louisiana",
    "me": "maine", "md": "maryland", "ma": "massachusetts", "mi": "michigan", "mn": "minnesota",
    "ms": "mississippi", "mo": "missouri", "mt": "montana", "ne": "nebraska", "nv": "nevada",
    "nh": "new hampshire", "nj": "new jersey", "nm": "new mexico", "ny": "new york", "nc": "north carolina",
    "nd": "north dakota", "oh": "ohio", "ok": "oklahoma", "or": "oregon", "pa": "pennsylvania",
    "ri": "rhode island", "sc": "south carolina", "sd": "south dakota", "tn": "tennessee", "tx": "texas",
    "ut": "utah", "vt": "vermont", "va": "virginia", "wa": "washington", "wv": "west virginia",
    "wi": "wisconsin", "wy": "wyoming", "dc": "district of columbia",
}
CA_PROVINCES = {
    "qc": "quebec", "on": "ontario", "bc": "british columbia", "ab": "alberta", "mb": "manitoba",
    "sk": "saskatchewan", "ns": "nova scotia", "nb": "new brunswick", "nl": "newfoundland and labrador",
    "pe": "prince edward island",
}

# Cities that often appear without a country (game industry hubs first).
CITIES = {
    "montreal": "Canada", "quebec city": "Canada", "toronto": "Canada", "vancouver": "Canada", "ottawa": "Canada",
    "edmonton": "Canada", "calgary": "Canada", "victoria": "Canada", "halifax": "Canada", "waterloo": "Canada",
    "los angeles": "United States", "san francisco": "United States", "seattle": "United States",
    "bellevue": "United States", "redmond": "United States", "kirkland": "United States", "austin": "United States",
    "irvine": "United States", "san diego": "United States", "san mateo": "United States", "san jose": "United States",
    "new york": "United States", "new york city": "United States", "nyc": "United States", "boston": "United States",
    "chicago": "United States", "santa monica": "United States", "playa vista": "United States", "culver city": "United States",
    "burbank": "United States", "carlsbad": "United States", "raleigh": "United States", "cary": "United States",
    "durham": "United States", "orlando": "United States", "salt lake city": "United States", "denver": "United States",
    "atlanta": "United States", "dallas": "United States", "plano": "United States", "frisco": "United States",
    "madison": "United States", "baltimore": "United States", "hunt valley": "United States", "portland": "United States",
    "san rafael": "United States", "novato": "United States", "emeryville": "United States", "oakland": "United States",
    "redwood city": "United States", "palo alto": "United States", "mountain view": "United States", "sunnyvale": "United States",
    "menlo park": "United States", "foster city": "United States", "burlingame": "United States", "las vegas": "United States",
    "philadelphia": "United States", "pittsburgh": "United States", "miami": "United States", "washington dc": "United States",
    "london": "United Kingdom", "guildford": "United Kingdom", "leamington spa": "United Kingdom", "brighton": "United Kingdom",
    "manchester": "United Kingdom", "sheffield": "United Kingdom", "edinburgh": "United Kingdom", "glasgow": "United Kingdom",
    "dundee": "United Kingdom", "cambridge": "United Kingdom", "oxford": "United Kingdom", "bristol": "United Kingdom",
    "leeds": "United Kingdom", "liverpool": "United Kingdom", "nottingham": "United Kingdom", "newcastle": "United Kingdom",
    "birmingham": "United Kingdom", "horsham": "United Kingdom", "derby": "United Kingdom", "warwick": "United Kingdom",
    "dublin": "Ireland", "paris": "France", "lyon": "France", "montpellier": "France", "bordeaux": "France",
    "annecy": "France", "berlin": "Germany", "hamburg": "Germany", "munich": "Germany", "münchen": "Germany",
    "frankfurt": "Germany", "cologne": "Germany", "köln": "Germany", "düsseldorf": "Germany", "karlsruhe": "Germany",
    "amsterdam": "Netherlands", "utrecht": "Netherlands", "rotterdam": "Netherlands", "brussels": "Belgium",
    "zurich": "Switzerland", "zürich": "Switzerland", "geneva": "Switzerland", "vienna": "Austria", "wien": "Austria",
    "barcelona": "Spain", "madrid": "Spain", "valencia": "Spain", "malaga": "Spain", "lisbon": "Portugal", "porto": "Portugal",
    "milan": "Italy", "rome": "Italy", "stockholm": "Sweden", "malmö": "Sweden", "malmo": "Sweden", "gothenburg": "Sweden",
    "göteborg": "Sweden", "uppsala": "Sweden", "skövde": "Sweden", "umeå": "Sweden", "oslo": "Norway",
    "copenhagen": "Denmark", "københavn": "Denmark", "aarhus": "Denmark", "helsinki": "Finland", "espoo": "Finland",
    "tampere": "Finland", "oulu": "Finland", "reykjavik": "Iceland", "reykjavík": "Iceland", "warsaw": "Poland",
    "kraków": "Poland", "krakow": "Poland", "wrocław": "Poland", "wroclaw": "Poland", "gdańsk": "Poland", "katowice": "Poland",
    "prague": "Czechia", "praha": "Czechia", "brno": "Czechia", "bratislava": "Slovakia", "budapest": "Hungary",
    "bucharest": "Romania", "cluj-napoca": "Romania", "sofia": "Bulgaria", "belgrade": "Serbia", "novi sad": "Serbia",
    "zagreb": "Croatia", "athens": "Greece", "limassol": "Cyprus", "tallinn": "Estonia", "riga": "Latvia",
    "vilnius": "Lithuania", "kyiv": "Ukraine", "kiev": "Ukraine", "istanbul": "Turkey", "ankara": "Turkey",
    "tel aviv": "Israel", "dubai": "United Arab Emirates", "abu dhabi": "United Arab Emirates", "riyadh": "Saudi Arabia",
    "cairo": "Egypt", "cape town": "South Africa", "johannesburg": "South Africa", "bangalore": "India",
    "bengaluru": "India", "hyderabad": "India", "pune": "India", "mumbai": "India", "chennai": "India", "gurgaon": "India",
    "gurugram": "India", "noida": "India", "new delhi": "India", "shanghai": "China", "beijing": "China",
    "shenzhen": "China", "chengdu": "China", "guangzhou": "China", "hangzhou": "China", "taipei": "Taiwan",
    "tokyo": "Japan", "osaka": "Japan", "kyoto": "Japan", "seoul": "South Korea", "pangyo": "South Korea",
    "seongnam": "South Korea", "singapore": "Singapore", "kuala lumpur": "Malaysia", "bangkok": "Thailand",
    "ho chi minh city": "Vietnam", "hanoi": "Vietnam", "manila": "Philippines", "jakarta": "Indonesia",
    "sydney": "Australia", "melbourne": "Australia", "brisbane": "Australia", "adelaide": "Australia", "perth": "Australia",
    "auckland": "New Zealand", "wellington": "New Zealand", "christchurch": "New Zealand", "são paulo": "Brazil",
    "sao paulo": "Brazil", "rio de janeiro": "Brazil", "buenos aires": "Argentina", "santiago": "Chile",
    "bogotá": "Colombia", "bogota": "Colombia", "medellín": "Colombia", "mexico city": "Mexico",
    "guadalajara": "Mexico", "montevideo": "Uruguay", "lima": "Peru", "san josé": "Costa Rica",
}

REGIONS = ["North America", "Europe", "Latin America", "Asia Pacific", "Middle East & Africa"]
REGION_WORDS = {
    "emea": "Europe", "europe": "Europe", "eu": "Europe", "european union": "Europe", "eea": "Europe",
    "north america": "North America", "americas": "North America", "latam": "Latin America",
    "latin america": "Latin America", "south america": "Latin America", "apac": "Asia Pacific", "asia": "Asia Pacific",
    "asia pacific": "Asia Pacific", "oceania": "Asia Pacific", "middle east": "Middle East & Africa", "africa": "Middle East & Africa",
    "mena": "Middle East & Africa",
}

_ALIAS: dict[str, str] = {}
for _name, (_region, _aliases) in COUNTRIES.items():
    _ALIAS[_name.lower()] = _name
    for _a in _aliases:
        if len(_a) > 2:
            _ALIAS[_a] = _name
_CODES = {a: n for n, (_r, al) in COUNTRIES.items() for a in al if len(a) == 2}
_STATE_NAMES = set(US_STATES.values())
_PROV_NAMES = set(CA_PROVINCES.values())

REMOTE_RE = re.compile(r"\b(remote|anywhere|work from home|wfh|distributed|telecommute|home[- ]based|fully remote)\b", re.I)
HYBRID_RE = re.compile(r"\bhybrid\b", re.I)


def region_of(country: str) -> str | None:
    c = COUNTRIES.get(country)
    return c[0] if c else None


def _fold(s: str) -> str:
    return unicodedata.normalize("NFKC", s).strip().lower()


def parse_location(text: str) -> dict:
    """-> {"countries": [...], "regions": [...], "city": str|None, "remote": bool, "hybrid": bool}"""
    raw = text or ""
    out = {"countries": [], "regions": [], "city": None, "remote": bool(REMOTE_RE.search(raw)),
           "hybrid": bool(HYBRID_RE.search(raw))}
    parts = [p for p in re.split(r"[,/|;()\-–—•]+|\s+-\s+|\bor\b", raw) if p.strip()]
    folded = [_fold(p) for p in parts]

    def add_country(c):
        if c and c not in out["countries"]:
            out["countries"].append(c)

    for i, f in enumerate(folded):
        f = re.sub(r"\b(remote|hybrid|on-?site|office|in|based|only|first|friendly|preferred|time ?zones?)\b", " ", f)
        f = " ".join(f.split()).strip(" .")
        if not f:
            continue
        if f in _ALIAS:
            add_country(_ALIAS[f])
        elif f in REGION_WORDS:
            r = REGION_WORDS[f]
            if r not in out["regions"]:
                out["regions"].append(r)
        elif f in CITIES:
            add_country(CITIES[f])
            out["city"] = out["city"] or parts[i].strip()
        elif f in _STATE_NAMES:
            add_country("United States")
        elif f in _PROV_NAMES:
            add_country("Canada")
        elif len(f) == 2 and f.isalpha():
            # "Austin, TX", "Montreal, QC", or a country code like "DE"
            if i > 0 and f in US_STATES:
                add_country("United States")
            elif i > 0 and f in CA_PROVINCES:
                add_country("Canada")
            elif f in _CODES:
                add_country(_CODES[f])
        else:
            for word_city, c in CITIES.items():
                if f.startswith(word_city + " ") and len(word_city) > 4:
                    add_country(c)
                    out["city"] = out["city"] or word_city.title()
                    break
    for c in out["countries"]:
        r = region_of(c)
        if r and r not in out["regions"]:
            out["regions"].append(r)
    if out["city"] is None and parts and not out["remote"]:
        first = parts[0].strip()
        if _fold(first) not in _ALIAS and _fold(first) not in REGION_WORDS and len(first) < 40:
            out["city"] = first
    return out
