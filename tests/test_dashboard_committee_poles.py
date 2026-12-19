from __future__ import annotations

import datetime as dt

from fed_chirp.analysis import divergence
from fed_chirp.output import dashboard


def _snap(means: dict[str, float]) -> divergence.DivergenceSnapshot:
    speakers = [divergence.SpeakerSnapshot(k, v, 1) for k, v in means.items()]
    hi = max(speakers, key=lambda s: s.mean)
    lo = min(speakers, key=lambda s: s.mean)
    return divergence.DivergenceSnapshot(
        asof=dt.date(2026, 12, 19), speakers=speakers,
        spread=hi.mean - lo.mean, stdev=0.0,
        hawk_key=hi.speaker_key, dove_key=lo.speaker_key,
        n_covered=len(speakers), n_total=len(speakers),
    )


def test_real_hawk_and_dove_keep_pole_labels():
    labels = dashboard._pole_labels(_snap({"a": 1.2, "b": -0.8}))
    assert labels == ("Hawk pole", "t-hawk", "Dove pole", "t-dove")


def test_lowest_speaker_still_hawkish_reads_least_hawkish():
    labels = dashboard._pole_labels(_snap({"waller": 1.9, "bowman": 0.4}))
    assert labels[2:] == ("Least hawkish", "t-hawk")
    assert labels[:2] == ("Hawk pole", "t-hawk")


def test_lowest_speaker_neutral_reads_least_hawkish_neutral():
    labels = dashboard._pole_labels(_snap({"a": 1.0, "b": 0.1}))
    assert labels[2:] == ("Least hawkish", "t-neutral")


def test_highest_speaker_still_dovish_reads_least_dovish():
    labels = dashboard._pole_labels(_snap({"a": -0.5, "b": -1.5}))
    assert labels == ("Least dovish", "t-dove", "Dove pole", "t-dove")
