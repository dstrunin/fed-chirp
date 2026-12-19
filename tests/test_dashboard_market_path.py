from __future__ import annotations

import datetime as dt

from bs4 import BeautifulSoup

from fed_chirp.analysis import futures as futures_analysis
from fed_chirp.output import dashboard


def _render(monkeypatch, bucket_rows):
    meetings = [dt.date(2027, 1, 27), dt.date(2027, 3, 17)]
    rates = [
        futures_analysis.MeetingRate(d, 4.10, 4.30, 20.0) for d in meetings
    ]
    monkeypatch.setattr(
        futures_analysis, "implied_rates_at_meetings", lambda *a, **k: rates
    )
    probs = iter(bucket_rows)
    monkeypatch.setattr(
        futures_analysis,
        "move_probabilities",
        lambda mr: futures_analysis.MoveProbabilities(
            mr.meeting_date, mr.delta_bp, next(probs)
        ),
    )
    monkeypatch.setattr(
        futures_analysis, "implied_rate_n_months_out", lambda *a, **k: None
    )
    ctx = dashboard.FuturesContext(
        chain={"FFF27": 95.7},
        chain_settle_date=dt.date(2026, 12, 18),
        upcoming_meetings=meetings,
        current_rate=4.10,
    )
    return BeautifulSoup(dashboard._market_path_section(ctx, []), "html.parser")


def test_all_zero_buckets_are_dropped(monkeypatch):
    soup = _render(monkeypatch, [
        {-25.0: 0.0, 0.0: 0.17, 25.0: 0.83, 50.0: 0.0, -50.0: 0.002},
        {-25.0: 0.23, 0.0: 0.77, 25.0: 0.0, 50.0: 0.0, -50.0: 0.0},
    ])
    headers = [th.get_text(strip=True) for th in soup.select("thead th")]
    assert headers == [
        "Meeting", "Implied rate after", "Δ at meeting",
        "Cut 25 bp", "Hold", "Hike 25 bp",
    ]
    # Remaining 0% cells are marked so the phone layout can hide them.
    zero_cells = soup.select("td.bucket-zero")
    assert [td.get_text() for td in zero_cells] == ["0%", "0%"]
    assert all(
        td.get_text() != "0%" for td in soup.select("td.bucket-cell")
        if "bucket-zero" not in td["class"]
    )


def test_phone_layout_hides_zero_bucket_cells():
    source = open(dashboard.__file__).read()
    mobile = source[source.index("@media (max-width: 720px)"):]
    assert "table.rxn td.bucket-zero {{ display: none; }}" in mobile
