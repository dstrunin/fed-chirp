"""Cleveland Fed pages carry a big site menu built from the same
div.component-content blocks as the speech. On short pages (vote statements)
the menu has more paragraphs than the speech, and the old parser stored the
menu text instead of the statement."""

from __future__ import annotations

import datetime as dt

import pytest
from bs4 import BeautifulSoup

from fed_chirp.fetchers.federalreserve import SpeechRef
from fed_chirp.fetchers.regional import ClevelandParser

_MENU = "".join(
    f"<p>{'We serve the American people as part of the US central bank.' if i == 0 else f'Menu item {i}'}</p>"
    for i in range(26)
)

PAGE = f"""
<html><head><title>Statement regarding July FOMC meeting vote</title>
<meta name="releaseDate" content="2026-07-31"></head>
<body>
<header><div class="component cf-mega-menu"><div class="component-content">{_MENU}</div></div></header>
<main>
  <div class="component content"><div class="component-content">Speech 07.31.2026</div></div>
  <div class="component rich-text"><div class="component-content">
    <p>At this week's meeting of the Federal Open Market Committee, I dissented.</p>
    <p>Inflation has been above our 2 percent goal for more than five years.</p>
    <p>I will continue to watch the data closely.</p>
  </div></div>
  <div class="component notes"><div class="component-content"><p>Suggested Citation Hammack</p></div></div>
</main>
<footer><div class="component cf-container"><div class="component-content">
  <p>Federal Reserve Bank of Cleveland</p><p>a</p><p>b</p><p>c</p><p>d</p><p>e</p>
</div></div></footer>
</body></html>
"""

REF = SpeechRef(
    url="https://www.clevelandfed.org/collections/speeches/2026/sp-20260731-x",
    speaker_key="cleveland_hammack", title="", pub_date=dt.date(2026, 7, 31),
    source="regional_js",
)


def test_reads_speech_not_site_menu():
    parsed = ClevelandParser()._parse_body(BeautifulSoup(PAGE, "lxml"), REF)
    assert parsed.body.startswith("At this week's meeting")
    assert "I will continue to watch the data closely." in parsed.body
    assert "We serve the American people" not in parsed.body
    assert "Suggested Citation" not in parsed.body
    assert "Federal Reserve Bank of Cleveland" not in parsed.body


def test_menu_only_page_is_an_error_not_a_body():
    page = PAGE.replace('class="component rich-text"', 'class="component other"')
    with pytest.raises(ValueError):
        ClevelandParser()._parse_body(BeautifulSoup(page, "lxml"), REF)
    menu_in_main = PAGE.replace(
        "<p>At this week's meeting", "<p>We serve the American people as part of the US central bank.</p><p>At")
    with pytest.raises(ValueError):
        ClevelandParser()._parse_body(BeautifulSoup(menu_in_main, "lxml"), REF)
