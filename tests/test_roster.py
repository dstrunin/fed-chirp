"""Tests for speaker tenure handling and the committed roster."""

from __future__ import annotations

import datetime as dt
from pathlib import Path

from fed_chirp.cli import _resolve_speaker_from_url
from fed_chirp.fetchers import federalreserve as frb
from fed_chirp.fetchers import fomc
from fed_chirp.fetchers import regional
from fed_chirp.fetchers.federalreserve import (
    Speaker, SpeechRef, current_speakers, load_speakers,
)

CONFIG = Path(__file__).resolve().parents[1] / "config" / "speakers.yaml"


def _sp(key, start=None, end=None, source="frb_board", region="Board"):
    return Speaker(key=key, name=key, role="Governor", rss=None, aliases=(),
                   region=region, source=source,
                   tenure_start=start, tenure_end=end)


def test_is_current_and_in_tenure():
    sp = _sp("x", dt.date(2020, 1, 1), dt.date(2026, 5, 21))
    assert sp.is_current(dt.date(2026, 5, 21))
    assert not sp.is_current(dt.date(2026, 5, 22))
    assert not sp.in_tenure(dt.date(2019, 12, 31))
    assert sp.in_tenure(dt.date(2024, 6, 1))
    open_ended = _sp("y")
    assert open_ended.is_current(dt.date(2030, 1, 1))


def test_current_speakers_drops_departed_only():
    a, b = _sp("a"), _sp("b", end=dt.date(2026, 2, 28))
    assert current_speakers([a, b], dt.date(2026, 12, 13)) == [a]
    assert current_speakers([a, b], dt.date(2026, 2, 1)) == [a, b]


def test_committed_roster_matches_fed_pages_2026_12_13():
    speakers = load_speakers(CONFIG)
    by_key = {s.key: s for s in speakers}
    today = dt.date(2026, 12, 13)
    current = {s.key for s in current_speakers(speakers, today)} - {"fomc"}
    board = {s.key for s in speakers if s.region == "Board"} & current
    assert board == {"warsh", "powell", "jefferson", "bowman", "barr", "cook", "waller"}
    assert len(current - board) == 12          # one head per regional bank
    assert by_key["warsh"].role == "Chair"
    assert by_key["powell"].role == "Governor"
    # Departed speakers stay in the config so their history keeps a name.
    assert by_key["miran"].tenure_end == dt.date(2026, 5, 21)
    assert by_key["atlanta_bostic"].tenure_end == dt.date(2026, 2, 28)
    assert "atlanta_venable" in current


def test_board_discovery_respects_tenure(monkeypatch):
    class _Feed:
        entries = [
            {"category": "Speech", "link": "u-old", "title": "old",
             "published": "Tue, 06 Mar 2007 00:00:00 GMT"},
            {"category": "Speech", "link": "u-new", "title": "new",
             "published": "Tue, 01 Dec 2026 00:00:00 GMT"},
        ]

    class _Entry(dict):
        def __getattr__(self, k):
            return self[k]

    _Feed.entries = [_Entry(e) for e in _Feed.entries]
    monkeypatch.setattr(frb.feedparser, "parse", lambda url: _Feed)
    sp = Speaker(key="warsh", name="W", role="Chair", rss="feed", aliases=(),
                 tenure_start=dt.date(2026, 5, 22))
    refs = frb._discover_frb_board([sp], None)
    assert [r.url for r in refs] == ["u-new"]


def test_regional_discovery_splits_shared_feed_by_tenure(monkeypatch):
    refs = [
        SpeechRef(url="u-feb", speaker_key="", title="", pub_date=dt.date(2026, 2, 20)),
        SpeechRef(url="u-jun", speaker_key="", title="", pub_date=dt.date(2026, 6, 1)),
    ]

    class _Parser:
        def discover(self, sp, since, *, pw=None):
            return [SpeechRef(url=r.url, speaker_key=sp.key, title="",
                              pub_date=r.pub_date) for r in refs]

    monkeypatch.setitem(regional.PARSERS, "old_pres", _Parser())
    monkeypatch.setitem(regional.PARSERS, "new_pres", _Parser())
    old = _sp("old_pres", dt.date(2017, 6, 5), dt.date(2026, 2, 28),
              source="regional_rss_html", region="Atlanta")
    new = _sp("new_pres", dt.date(2026, 3, 1),
              source="regional_rss_html", region="Atlanta")
    out = regional.discover_regional([old, new], None)
    assert {(r.speaker_key, r.url) for r in out} == {
        ("old_pres", "u-feb"), ("new_pres", "u-jun"),
    }


def test_presser_credited_to_chair_of_the_day():
    assert fomc.chair_key_on(dt.date(2026, 4, 29)) == "powell"
    assert fomc.chair_key_on(dt.date(2026, 5, 22)) == "warsh"
    assert fomc.chair_key_on(dt.date(2026, 12, 9)) == "warsh"


def test_regional_url_goes_to_current_president():
    speakers = load_speakers(CONFIG)
    sp = _resolve_speaker_from_url(
        "https://www.atlantafed.org/news-and-events/speeches/2026/12/01/x", speakers)
    assert sp is not None and sp.key == "atlanta_venable"
    sp = _resolve_speaker_from_url(
        "https://www.federalreserve.gov/newsevents/speech/warsh20261201a.htm", speakers)
    assert sp is not None and sp.key == "warsh"
