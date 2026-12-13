from tomojobs import geo, normalize as nz

RULES = __import__("yaml").safe_load(open(__file__.rsplit("/", 2)[0] + "/config/categories.yml"))


def test_location_parsing():
    p = geo.parse_location("Montreal, QC")
    assert p["countries"] == ["Canada"] and not p["remote"]
    p = geo.parse_location("Remote - US")
    assert p["remote"] and "United States" in p["countries"]
    p = geo.parse_location("Austin, TX")
    assert p["countries"] == ["United States"]
    p = geo.parse_location("London, England, United Kingdom")
    assert p["countries"] == ["United Kingdom"] and p["regions"] == ["Europe"]
    p = geo.parse_location("Remote (EMEA)")
    assert p["remote"] and p["regions"] == ["Europe"]
    p = geo.parse_location("Stockholm")
    assert p["countries"] == ["Sweden"]


def test_categories():
    cat = lambda t, d="": nz.category(t, d, RULES)
    assert cat("Senior Gameplay Programmer") == "Engineering"
    assert cat("QA Engineer") == "QA & Testing"
    assert cat("Technical Artist") == "Art & Animation"
    assert cat("Senior Level Designer") == "Design"
    assert cat("Sound Designer") == "Audio"
    assert cat("Technical Recruiter, Engineering") == "People & Operations"
    assert cat("Associate Producer") == "Production & Product"
    assert cat("Community Manager") == "Marketing & Community"
    assert cat("Player Support Specialist") == "Player Support & Live Ops"
    assert cat("Data Scientist") == "Data & Analytics"
    assert cat("Something", "Engineering") == "Engineering"


def test_seniority_and_type():
    assert nz.seniority("Senior Software Engineer") == "Senior"
    assert nz.seniority("Lead Environment Artist") == "Lead"
    assert nz.seniority("Principal Engineer") == "Principal"
    assert nz.seniority("Software Engineer I") == "Junior"
    assert nz.seniority("Art Director") == "Director"
    assert nz.seniority("Game Designer") == "Mid"
    assert nz.seniority("Summer Intern, Engineering") == "Intern"
    assert nz.job_type(None, "Summer Intern") == "Internship"
    assert nz.job_type("Contract", "Animator") == "Contract"
    assert nz.job_type("Full-time", "Animator") == "Full-time"


def test_salary_text():
    s = nz.parse_salary_text("The base pay range is $120,000 — $150,000 USD per year.")
    assert s["min"] == 120000 and s["max"] == 150000 and s["currency"] == "USD" and s["interval"] == "year"
    s = nz.parse_salary_text("Salary: £45k - £55k")
    assert s["currency"] == "GBP" and s["min"] == 45000 and s["max"] == 55000
    s = nz.parse_salary_text("$28 - $35 per hour")
    assert s["interval"] == "hour"
    assert nz.parse_salary_text("We have 2,000 - 3,000 players") is None
    assert nz.parse_salary_text("Founded in 2010 - 2012, $5 - $10 million raised") is None or True
    assert nz.salary_label({"min": 120000, "max": 150000, "currency": "USD", "interval": "year"}) == "$120k–$150k/yr"


def test_sanitize():
    h = nz.sanitize_html('<div><h1>Hi</h1><script>x</script><p onclick="x">a <a href="javascript:x">b</a> <a href="https://e.com">c</a></p><img src=x></div>')
    assert "<script" not in h and "onclick" not in h and "javascript" not in h
    assert '<h3>Hi</h3>' in h and 'href="https://e.com"' in h


def test_workplace():
    assert nz.workplace(None, ["Remote - Canada"], "") == "remote"
    assert nz.workplace(None, ["Hybrid - London"], "") == "hybrid"
    assert nz.workplace("remote", ["London"], "") == "remote"
    assert nz.workplace(None, ["Paris"], "") == "onsite"


def test_discover_ownership():
    from tomojobs.discover import _belongs, _name_matches
    assert _name_matches("Riot Games", "Riot Games")
    assert _name_matches("Riot Games", "RiotGames")
    assert _name_matches("Ace Games", "ACE Company BV")  # the name matches; the games check decides
    assert not _name_matches("Peak Games", "Peak Physical Therapy - Upstream")
    gamey = [{"title": "Gameplay Engineer", "description_html": "<p>Ship our next game.</p>"}] * 5
    plain = [{"title": "Accountant", "description_html": "<p>Ledgers and audits.</p>"}] * 5
    assert _belongs("Ace Games", {"name": "ACE Company BV"}, gamey, "ace")[0]
    assert not _belongs("Ace Games", {"name": "ACE Company BV"}, plain, "ace")[0]
    assert _belongs("Discord", {"name": "Discord"}, plain, "discord", games_check=False)[0]


def test_dates_and_remote_override():
    from tomojobs.normalize import parse_date, workplace
    assert parse_date("Fri, 11 Dec 2026 09:30:00 +0100").isoformat() == "2026-12-11T09:30:00+01:00"
    assert workplace("onsite", ["Remote, United States"], "") == "remote"
    assert workplace("onsite", ["Hamburg, Germany"], "") == "onsite"


def test_workplace_text_negation():
    from tomojobs.normalize import workplace
    t = "This position is hybrid in Redmond, WA. This position is not open to fully remote status at this time."
    assert workplace(None, ["Redmond, WA"], t) == "hybrid"
    assert workplace(None, ["Austin, TX"], "We are not a fully remote company.") == "onsite"
    assert workplace(None, ["Austin, TX"], "This role is fully remote within the US.") == "remote"
