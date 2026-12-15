"""Fed Chirp watchdog (ops/duet/watchdog.py): no network, no git, no scan."""
import datetime as dt
import importlib.util
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("duet_watchdog", ROOT / "ops/duet/watchdog.py")
w = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(w)

UTC = dt.timezone.utc


def t(s):
    return dt.datetime.fromisoformat(s)


def test_expected_run_is_todays_once_grace_has_passed():
    # Tue Dec 15 2026, 9:30 PM ET = 02:30 UTC Wed
    assert w.expected_run_start(t("2026-12-16T02:30:00+00:00")) == t("2026-12-15T18:11:00-05:00")


def test_expected_run_is_yesterdays_before_grace_ends():
    # Tue 7:00 PM ET: today's run may still be going, so Monday's is expected
    assert w.expected_run_start(t("2026-12-16T00:00:00+00:00")) == t("2026-12-14T18:11:00-05:00")


def test_monday_morning_expects_fridays_run():
    assert w.expected_run_start(t("2026-12-14T14:00:00+00:00")) == t("2026-12-11T18:11:00-05:00")


def test_run_that_landed_passes_and_missing_run_fails():
    now = t("2026-12-16T02:30:00+00:00")
    assert w.check_last_run(t("2026-12-15T18:16:37-05:00"), now) is None
    msg = w.check_last_run(t("2026-12-14T18:16:37-05:00"), now)
    assert msg and "Tue Dec 15 6:11 PM ET" in msg
    assert w.check_last_run(None, now) == "no scan commit found on main"


def test_dst_is_respected():
    # Jul 1 2026, 10 PM EDT = 02:00 UTC Jul 2
    assert w.expected_run_start(t("2026-07-02T02:00:00+00:00")) == t("2026-07-01T18:11:00-04:00")


def _dates(*days):
    return [dt.date.fromisoformat(d) for d in days]


SPEAKER = {"key": "x", "name": "X", "tenure_start_date": dt.date(2020, 1, 1)}
BUSY = _dates("2026-05-01", "2026-05-15", "2026-06-01", "2026-06-10", "2026-06-25")


def test_busy_speaker_gone_quiet_fails():
    found = w.check_quiet(SPEAKER, BUSY, dt.date(2026, 8, 25), {})
    assert found and found[0] == "FAIL" and "nothing since 2026-06-25" in found[1]
    assert w.check_quiet(SPEAKER, BUSY, dt.date(2026, 8, 20), {}) is None


def test_known_quiet_suppresses_until_new_item_or_expiry():
    today = dt.date(2026, 9, 1)
    known = {"x": dt.date(2026, 8, 30)}
    assert w.check_quiet(SPEAKER, BUSY, today, known)[0] == "known"
    # Expired after 90 days
    assert w.check_quiet(SPEAKER, BUSY, dt.date(2026, 12, 1), known)[0] == "FAIL"
    # A newer item than the check date makes the entry stale
    later = BUSY + _dates("2026-09-02")
    assert w.check_quiet(SPEAKER, later, dt.date(2026, 12, 1), {"x": dt.date(2026, 9, 1)})[0] == "FAIL"


def test_new_speaker_gets_time_before_flagging():
    sp = {"key": "n", "name": "N", "tenure_start_date": dt.date(2026, 11, 1)}
    assert w.check_quiet(sp, [], dt.date(2026, 12, 15), {}) is None
    assert w.check_quiet(sp, [], dt.date(2027, 3, 15), {})[0] == "FAIL"


def test_speaker_reader_matches_yaml():
    today = dt.date(2026, 12, 15)
    ours = {s["key"] for s in w.load_current_speakers(ROOT / "config/speakers.yaml", today)}
    data = yaml.safe_load((ROOT / "config/speakers.yaml").read_text())["speakers"]
    theirs = set()
    for s in data:
        start, end = s.get("tenure_start"), s.get("tenure_end")
        if s.get("source") == "fomc" or (start and start > today) or (end and end < today):
            continue
        theirs.add(s["key"])
    assert ours == theirs and len(ours) > 10


def test_known_quiet_file_parses():
    known = w.load_known_quiet(ROOT / "ops/duet/known_quiet.txt")
    assert all(isinstance(d, dt.date) for d in known.values())
