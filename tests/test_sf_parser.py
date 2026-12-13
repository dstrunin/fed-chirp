"""San Francisco listing: Daly's own page (WordPress query loop).

The bank-wide listing's first page can hold only other Fed speeches, which
made discovery return nothing while Daly was quiet (found Dec 13, 2026).
"""
import datetime as dt

from bs4 import BeautifulSoup

from fed_chirp.fetchers.federalreserve import Speaker
from fed_chirp.fetchers.regional import SanFranciscoParser

DALY_PAGE = """
<div class="wp-block-query"><ul class="wp-block-post-template">
 <li class="wp-block-post post-295503 sffed_speeches">
  <h2 class="wp-block-post-title"><a href="https://www.frbsf.org/news-and-media/speeches/mary-c-daly/2026/04/many-voices-one-purpose/">Regionalism at the Federal Reserve: Many Voices, One Purpose</a></h2>
  <div class="wp-block-post-date"><time datetime="2026-04-08T10:07:27-07:00">April 8, 2026</time></div>
  <div class="wp-block-post-excerpt"><p>St. George, Utah</p></div>
 </li>
 <li class="wp-block-post post-262893 sffed_speeches">
  <h2 class="wp-block-post-title"><a href="https://www.frbsf.org/news-and-media/speeches/mary-c-daly/2026/02/the-ai-moment-possibilities-productivity-and-policy/">The AI Moment</a></h2>
  <div class="wp-block-post-date"><time datetime="2026-02-17T09:00:00-08:00">February 17, 2026</time></div>
 </li>
</ul></div>
"""

BANKWIDE_PAGE_WITHOUT_DALY = """
<div class="fwpl-result"><a href="https://www.frbsf.org/news-and-media/speeches/system-speeches/2026/11/american-inequality-future-of-ai/">Other speech</a><div>November 20, 2026</div></div>
"""


def _speaker():
    return Speaker(key="sf_daly", name="Mary C. Daly", role="President", rss=None,
                   aliases=("daly",), source="regional_html",
                   index_url="https://www.frbsf.org/news-and-media/speeches/mary-c-daly/",
                   region="San Francisco", tenure_start=dt.date(2018, 10, 1))


def test_daly_page_lists_her_speeches_with_dates():
    refs = SanFranciscoParser()._parse_index(BeautifulSoup(DALY_PAGE, "lxml"), _speaker(), None)
    assert [(r.pub_date, r.url.rsplit("/", 2)[-2]) for r in refs] == [
        (dt.date(2026, 4, 8), "many-voices-one-purpose"),
        (dt.date(2026, 2, 17), "the-ai-moment-possibilities-productivity-and-policy"),
    ]


def test_since_filter_applies():
    refs = SanFranciscoParser()._parse_index(
        BeautifulSoup(DALY_PAGE, "lxml"), _speaker(), dt.date(2026, 3, 1))
    assert len(refs) == 1


def test_bankwide_page_without_daly_gives_nothing():
    refs = SanFranciscoParser()._parse_index(
        BeautifulSoup(BANKWIDE_PAGE_WITHOUT_DALY, "lxml"), _speaker(), None)
    assert refs == []
