"""The blogs, links and Patreon zones (site.yml blogs_page / patreon, config/links.yml)."""

from __future__ import annotations

from datetime import timedelta

import pytest

from tests.conftest import use_config
from tests.test_build import NOW, blog, solo_stories
from tomopress import build, config

SITE = "name: Zone Test\nsubject: testing\n"
SOURCES = ("- name: Outlet 0\n  feed: https://o0.example.com/feed\n"
           "- name: Ana's Notes\n  feed: https://ana.example.com/feed\n  kind: blog\n"
           "- name: Bo Writes\n  feed: https://bo.example.com/feed\n  kind: blog\n")
LINKS = """- title: Our other sites
  links:
    - name: tomotiki tech
      url: https://tech.tomotiki.app/
      note: Tech news with a pulse
    - name: tomotiki manutd
      url: https://manutd.tomotiki.app/
- title: Friends
  links:
    - name: Example
      url: https://www.example.com/
"""


def posts():
    return [blog(1, "Ana's Notes", "Why small sites win", 90), blog(2, "Bo Writes", "A week offline", 600),
            blog(3, "Ana's Notes", "An older post", 900)]


def make(tmp_path, monkeypatch, site=SITE, sources=SOURCES, links=None):
    cdir = use_config(monkeypatch, tmp_path / "config", site, sources)
    if links is not None:
        (cdir / "links.yml").write_text(links)
        config.reset()
    out = tmp_path / "site"
    build.build(solo_stories(), posts(), out, NOW)
    return out


def test_blogs_page_lists_every_post_newest_first(tmp_path, monkeypatch):
    out = make(tmp_path, monkeypatch)
    page = (out / "blogs" / "index.html").read_text()
    assert "<title>Blogs · Zone Test</title>" in page
    for title in ("Why small sites win", "A week offline", "An older post"):   # every post, not one per blog
        assert title in page
    assert page.index("Why small sites win") < page.index("A week offline") < page.index("An older post")
    home = (out / "index.html").read_text()
    assert 'href="./blogs/"' in home                     # the rail box and the footer point to it
    assert "All blog posts" in home
    assert "blogs/" in (out / "sitemap.xml").read_text()


def test_blogs_page_can_be_turned_off_and_is_removed(tmp_path, monkeypatch):
    out = make(tmp_path, monkeypatch)
    assert (out / "blogs" / "index.html").is_file()
    make(tmp_path, monkeypatch, site=SITE + "blogs_page: false\n")
    assert not (out / "blogs").exists()
    assert "blogs/" not in (out / "index.html").read_text()


def test_no_blogs_page_without_blog_sources(tmp_path, monkeypatch):
    out = make(tmp_path, monkeypatch, sources="- name: Outlet 0\n  feed: https://o0.example.com/feed\n")
    assert not (out / "blogs").exists()


def test_links_box_and_page(tmp_path, monkeypatch):
    out = make(tmp_path, monkeypatch, links=LINKS)
    home = (out / "index.html").read_text()
    box = home.split('class="card links"', 1)[1].split("</section>", 1)[0]
    assert 'href="https://tech.tomotiki.app/"' in box and "Tech news with a pulse" in box
    assert 'href="./links/"' in box                      # two groups: "All links" leads to the page
    page = (out / "links" / "index.html").read_text()
    assert "Our other sites" in page and "Friends" in page and "example.com<" in page
    assert page.count('class="card links"') == 0         # the page doesn't repeat the box
    assert 'href="./links/"' in home.split("<footer>", 1)[1]


def test_plain_list_of_links(tmp_path, monkeypatch):
    out = make(tmp_path, monkeypatch, links="- name: Example\n  url: https://example.com/\n")
    assert config.load().links[0].title == "" and config.load().all_links[0].name == "Example"
    assert (out / "links" / "index.html").is_file()


def test_no_links_zone_without_links(tmp_path, monkeypatch):
    out = make(tmp_path, monkeypatch)
    assert 'class="card links"' not in (out / "index.html").read_text()
    assert not (out / "links").exists()


def test_bad_link_is_explained(tmp_path, monkeypatch):
    with pytest.raises(config.ConfigError, match="https://"):
        make(tmp_path, monkeypatch, links="- name: Bad\n  url: javascript:alert(1)\n")


def test_patreon_is_off_by_default(tmp_path, monkeypatch):
    out = make(tmp_path, monkeypatch)
    html = (out / "index.html").read_text()
    assert "patreon" not in html.lower()
    assert config.load().site.patreon.on is False


def test_patreon_box_and_footer_link(tmp_path, monkeypatch):
    out = make(tmp_path, monkeypatch, site=SITE + "patreon:\n  enabled: true\n  url: https://www.patreon.com/zonetest\n")
    html = (out / "index.html").read_text()
    box = html.split('class="card support"', 1)[1].split("</section>", 1)[0]
    assert "Support Zone Test" in box and 'href="https://www.patreon.com/zonetest"' in box
    assert "Support on Patreon" in box
    assert 'href="https://www.patreon.com/zonetest"' in html.split("<footer>", 1)[1]
    assert "<script" not in box and "<img" not in box   # a plain link, nothing loaded from Patreon


def test_patreon_own_words(tmp_path, monkeypatch):
    out = make(tmp_path, monkeypatch, site=SITE + "patreon:\n  enabled: true\n  url: https://patreon.com/zt\n"
                                                    "  text: Keep the lights on.\n  button: Chip in\n")
    box = (out / "index.html").read_text().split('class="card support"', 1)[1].split("</section>", 1)[0]
    assert "Keep the lights on." in box and "Chip in" in box


@pytest.mark.parametrize("block, msg", [
    ("patreon:\n  enabled: true\n", "needs url"),
    ("patreon:\n  enabled: true\n  url: https://evil.example.com/patreon.com/x\n", "Patreon page"),
])
def test_patreon_checks(tmp_path, monkeypatch, block, msg):
    with pytest.raises(config.ConfigError, match=msg):
        make(tmp_path, monkeypatch, site=SITE + block)


def test_disabled_patreon_may_keep_its_url(tmp_path, monkeypatch):
    out = make(tmp_path, monkeypatch, site=SITE + "patreon:\n  enabled: false\n  url: https://www.patreon.com/zt\n")
    assert "patreon.com" not in (out / "index.html").read_text()
