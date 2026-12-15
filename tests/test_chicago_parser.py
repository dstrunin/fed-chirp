"""Chicago listing: Goolsbee's own page, homepage only as a fallback.

The homepage was the only entry point and links just the latest speech;
on Dec 14, 2026 it linked none, so discovery returned nothing. Slugs also
moved to short month names ("sept-30-"), which the old parser dated Jan 1.
"""
import datetime as dt

import pytest
from bs4 import BeautifulSoup

from fed_chirp.fetchers import regional
from fed_chirp.fetchers.federalreserve import Speaker
from fed_chirp.fetchers.regional import ChicagoParser, _chicago_slug_date

BIO_PAGE = """
<section id="bio"><p>Goolsbee served on the Council of Economic Advisers.</p>
 <a href="/publications/speeches/2019/some-other-presidents-speech">not his</a></section>
<section id="speeches" class="peopleTab-panel">
 <h2>Speeches</h2>
 <h3 class="publication__type">2026</h3>
 <div class="peoplePublication__container"><div class="cfedPublicationTitle">
  <a href="/publications/speeches/2026/nov-12-yahoo-finance-invest" title="Yahoo Finance Invest 2026">Yahoo Finance Invest 2026</a></div></div>
 <div class="peoplePublication__container"><div class="cfedPublicationTitle">
  <a href="/publications/speeches/2026/dec-11-chicago-economic-outlook-symposium" title="Outlook Symposium">Chicago Fed Annual Economic Outlook Symposium</a></div></div>
 <div class="peoplePublication__container"><div class="cfedPublicationTitle">
  <a href="/publications/speeches/2026/sept-30-norc" title="NORC">NORC</a></div></div>
 <div class="peoplePublication__container"><div class="cfedPublicationTitle">
  <a href="/publications/speeches/2026/june-25-chicago-council" title="Chicago Council">Chicago Council</a></div></div>
 <h3 class="publication__type">2025</h3>
 <div class="peoplePublication__container"><div class="cfedPublicationTitle">
  <a href="/publications/speeches/2025/11-20-cfa-society-indianapolis-annual-lunch" title="CFA">CFA Society Indianapolis</a></div></div>
</section>
"""

HOMEPAGE_WITHOUT_SPEECH = "<main><a href='/research/data'>Data</a></main>"
HOMEPAGE_WITH_SPEECH = (
    "<main><a href='https://www.chicagofed.org/publications/speeches/2026/"
    "dec-11-chicago-economic-outlook-symposium?sc_lang=en'>Latest</a></main>"
)


def _speaker(index_url="https://www.chicagofed.org/people/g/austan-goolsbee"):
    return Speaker(key="chicago_goolsbee", name="Austan D. Goolsbee", role="President",
                   rss=None, aliases=(), source="regional_js", index_url=index_url,
                   region="Chicago", tenure_start=dt.date(2023, 1, 9))


def _parse(html, since=None):
    return ChicagoParser()._parse_index(BeautifulSoup(html, "lxml"), _speaker(), since)


@pytest.mark.parametrize("year,slug,expected", [
    (2026, "june-25-chicago-council", dt.date(2026, 6, 25)),
    (2026, "jul-14-kenosha-business-alliance", dt.date(2026, 7, 14)),
    (2026, "sept-30-norc", dt.date(2026, 9, 30)),
    (2026, "apr-7-detroit-economic-club", dt.date(2026, 4, 7)),
    (2026, "dec-11-chicago-economic-outlook-symposium", dt.date(2026, 12, 11)),
    (2025, "11-20-cfa-society-indianapolis-annual-lunch", dt.date(2025, 11, 20)),
    (2025, "april-10-austan-goolsbee-economic-club-new-york", dt.date(2025, 4, 10)),
    (2026, "inflation-speeches", None),
    (2026, "feb-30-not-a-day", None),
])
def test_slug_dates(year, slug, expected):
    assert _chicago_slug_date(year, slug) == expected


def test_bio_page_lists_only_his_speeches_newest_first():
    refs = _parse(BIO_PAGE)
    assert [(r.pub_date, r.url) for r in refs] == [
        (dt.date(2026, 12, 11), "https://www.chicagofed.org/publications/speeches/2026/dec-11-chicago-economic-outlook-symposium"),
        (dt.date(2026, 11, 12), "https://www.chicagofed.org/publications/speeches/2026/nov-12-yahoo-finance-invest"),
        (dt.date(2026, 9, 30), "https://www.chicagofed.org/publications/speeches/2026/sept-30-norc"),
        (dt.date(2026, 6, 25), "https://www.chicagofed.org/publications/speeches/2026/june-25-chicago-council"),
        (dt.date(2025, 11, 20), "https://www.chicagofed.org/publications/speeches/2025/11-20-cfa-society-indianapolis-annual-lunch"),
    ]
    assert refs[0].title == "Chicago Fed Annual Economic Outlook Symposium"


def test_since_filter_uses_slug_dates():
    refs = _parse(BIO_PAGE, since=dt.date(2026, 7, 1))
    assert [r.pub_date for r in refs] == [
        dt.date(2026, 12, 11), dt.date(2026, 11, 12), dt.date(2026, 9, 30)]


def test_homepage_link_query_string_is_dropped():
    refs = _parse(HOMEPAGE_WITH_SPEECH)
    assert [r.url for r in refs] == [
        "https://www.chicagofed.org/publications/speeches/2026/dec-11-chicago-economic-outlook-symposium"]


class _FakeBrowser:
    def __init__(self, pages):
        self.pages, self.calls = pages, []

    def html(self, url, **_):
        self.calls.append(url)
        return self.pages[url]


def test_discover_reads_bio_page_over_http(monkeypatch):
    calls = []
    monkeypatch.setattr(regional, "_http_get", lambda url: calls.append(url) or BIO_PAGE)
    pw = _FakeBrowser({})
    refs = ChicagoParser().discover(_speaker(), dt.date(2026, 1, 1), pw=pw)
    assert calls == ["https://www.chicagofed.org/people/g/austan-goolsbee"]
    assert pw.calls == []
    assert len(refs) == 4


def test_discover_falls_back_to_homepage_when_bio_page_fails(monkeypatch):
    def broken(url):
        raise regional.requests.ConnectionError("down")
    monkeypatch.setattr(regional, "_http_get", broken)
    pw = _FakeBrowser({"https://www.chicagofed.org": HOMEPAGE_WITH_SPEECH})
    refs = ChicagoParser().discover(_speaker(), dt.date(2026, 1, 1), pw=pw)
    assert pw.calls == ["https://www.chicagofed.org"]
    assert [r.pub_date for r in refs] == [dt.date(2026, 12, 11)]


def test_discover_raises_when_every_entry_point_fails(monkeypatch):
    def broken(url):
        raise regional.requests.ConnectionError("down")
    monkeypatch.setattr(regional, "_http_get", broken)
    with pytest.raises(regional.requests.ConnectionError):
        ChicagoParser().discover(_speaker(), None, pw=None)


def test_empty_homepage_alone_gives_nothing(monkeypatch):
    monkeypatch.setattr(regional, "_http_get", lambda url: HOMEPAGE_WITHOUT_SPEECH)
    refs = ChicagoParser().discover(_speaker("https://www.chicagofed.org"), None, pw=None)
    assert refs == []


def test_scan_looks_back_a_year(monkeypatch):
    monkeypatch.setattr(regional, "_http_get", lambda url: BIO_PAGE)

    class _Today(dt.date):
        @classmethod
        def today(cls):
            return cls(2026, 12, 15)
    monkeypatch.setattr(regional.dt, "date", _Today)
    refs = ChicagoParser().discover(_speaker(), None, pw=None)
    # Nov 20, 2025 is more than a year before Dec 15, 2026: left out.
    assert [r.pub_date.year for r in refs] == [2026, 2026, 2026, 2026]


def test_body_comes_from_largest_text_block():
    page = """<html><head><title>OMFIF</title></head><body>
    <div class="cfedContent__text"><p>On September 21, Goolsbee spoke in London.</p></div>
    <div class="cfedContent__text"><p>Introduction</p><p>Supply shocks matter.</p><p>Inflation is high.</p></div>
    </body></html>"""
    ref = regional.SpeechRef(url="u", speaker_key="chicago_goolsbee", title="t",
                             pub_date=dt.date(2026, 9, 21), source="regional_js")
    parsed = ChicagoParser()._parse_body(BeautifulSoup(page, "lxml"), ref)
    assert "Supply shocks matter." in parsed.body
    assert "London" not in parsed.body
    assert parsed.date == dt.date(2026, 9, 21)
