#!/usr/bin/env python3
"""Fed Chirp watchdog: catch the failures the daily run can't report itself.

Read-only and stdlib only, so it runs on a bare clone with no setup:
    python3 -I ops/duet/watchdog.py --repo .

Checks
  1. The daily run happened: the newest "scan:" commit is at least as new as
     the most recent weekday run time (18:11 New York time) that is more than
     GRACE_HOURS old. A run that never fired, stopped before pushing or
     failed to push leaves no scan commit, so this catches all three.
  2. No source has gone quiet: for each current speaker, the newest item the
     scanner has seen (stored speech or recorded skip) is compared with that
     speaker's own longest gap over the last two years. A source that keeps
     answering but stops yielding new items (a moved page, a parser that
     reads the wrong links) passes the daily source check but shows up here.
     Speakers checked and confirmed quiet are listed in known_quiet.txt.

Prints one line per finding. Exit 0: healthy. Exit 1: at least one FAIL.
No network, no scoring, no database writes, no email.
"""

from __future__ import annotations

import argparse
import datetime as dt
import re
import sqlite3
import subprocess
import sys
from pathlib import Path
from zoneinfo import ZoneInfo

NY = ZoneInfo("America/New_York")
RUN_TIME = dt.time(18, 11)  # the weekday routine's start time, New York
GRACE_HOURS = 2.0           # time the run gets to finish and push
LOOKBACK_DAYS = 730
MIN_QUIET_DAYS = 60         # never flag a speaker quiet for less than this
QUIET_MARGIN_DAYS = 14      # added to the speaker's own longest gap
DEFAULT_QUIET_DAYS = 120    # for speakers with too little history
MIN_GAPS = 3
KNOWN_QUIET_DAYS = 90       # how long a known_quiet entry stays valid
KNOWN_QUIET = Path(__file__).with_name("known_quiet.txt")


# ---------- check 1: the daily run happened ----------

def expected_run_start(now: dt.datetime) -> dt.datetime:
    """Most recent weekday RUN_TIME (New York) at least GRACE_HOURS before now."""
    cutoff = (now - dt.timedelta(hours=GRACE_HOURS)).astimezone(NY)
    day = cutoff.date()
    while True:
        start = dt.datetime.combine(day, RUN_TIME, tzinfo=NY)
        if day.weekday() < 5 and start <= cutoff:
            return start
        day -= dt.timedelta(days=1)


def check_last_run(last_scan: dt.datetime | None, now: dt.datetime) -> str | None:
    """Return a FAIL message, or None when the latest expected run landed."""
    expected = expected_run_start(now)
    if last_scan is None:
        return "no scan commit found on main"
    # A run starts a few minutes after the routine fires; allow it to start
    # up to 10 minutes early in case the routine fires ahead of time.
    if last_scan < expected - dt.timedelta(minutes=10):
        return (
            f"no daily run since {_ny(last_scan)}; the run due "
            f"{_ny(expected)} left no scan commit"
        )
    return None


def last_scan_commit(repo: Path) -> dt.datetime | None:
    out = subprocess.run(
        ["git", "-C", str(repo), "log", "-1", "--format=%cI", "--grep=^scan:", "HEAD"],
        text=True, capture_output=True, check=True,
    ).stdout.strip()
    return dt.datetime.fromisoformat(out) if out else None


def _ny(t: dt.datetime) -> str:
    local = t.astimezone(NY)
    return local.strftime("%a %b %d %I:%M %p ET").replace(" 0", " ")


# ---------- check 2: no source has gone quiet ----------

def load_current_speakers(config: Path, today: dt.date) -> list[dict]:
    """Minimal reader for config/speakers.yaml (keeps this script stdlib-only)."""
    speakers: list[dict] = []
    entry: dict | None = None
    for raw in config.read_text(encoding="utf-8").splitlines():
        line = raw.split(" #", 1)[0].rstrip()
        m = re.match(r"^\s*-\s+key:\s*(\S+)$", line)
        if m:
            entry = {"key": m.group(1)}
            speakers.append(entry)
            continue
        m = re.match(r"^\s+(name|source|tenure_start|tenure_end):\s*(.+)$", line)
        if m and entry is not None:
            entry[m.group(1)] = m.group(2).strip().strip("\"'")
    current = []
    for s in speakers:
        if s.get("source") == "fomc":
            continue
        start = _date(s.get("tenure_start"))
        end = _date(s.get("tenure_end"))
        if (start and start > today) or (end and end < today):
            continue
        s["tenure_start_date"] = start
        current.append(s)
    return current


def _date(value: str | None) -> dt.date | None:
    if not value or value in ("null", "~"):
        return None
    return dt.date.fromisoformat(value[:10])


def seen_dates(db: Path, speaker_key: str) -> list[dt.date]:
    """Dates of every item the scanner saw for this speaker, stored or skipped.

    Skips whose date is a year-only placeholder (Jan 1) are left out.
    """
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        rows = con.execute(
            "SELECT speech_date FROM speeches WHERE speaker_key=? AND doc_type='speech' "
            "UNION SELECT pub_date FROM processing_skips WHERE speaker_key=?",
            (speaker_key, speaker_key),
        ).fetchall()
    finally:
        con.close()
    dates = set()
    for (value,) in rows:
        if not value:
            continue
        d = dt.date.fromisoformat(str(value)[:10])
        if (d.month, d.day) != (1, 1):
            dates.add(d)
    return sorted(dates)


def quiet_limit_days(dates: list[dt.date], today: dt.date) -> int:
    recent = [d for d in dates if d >= today - dt.timedelta(days=LOOKBACK_DAYS)]
    gaps = [(b - a).days for a, b in zip(recent, recent[1:])]
    if len(gaps) < MIN_GAPS:
        return DEFAULT_QUIET_DAYS
    return max(MIN_QUIET_DAYS, max(gaps) + QUIET_MARGIN_DAYS)


def check_quiet(speaker: dict, dates: list[dt.date], today: dt.date,
                known: dict[str, dt.date]) -> tuple[str, str] | None:
    """Return ("FAIL"|"known", message) when the speaker looks quiet, else None."""
    limit = quiet_limit_days(dates, today)
    last = dates[-1] if dates else None
    start = speaker.get("tenure_start_date")
    reference = max(d for d in (last, start) if d) if (last or start) else None
    if reference is None or (today - reference).days <= limit:
        return None
    since = f"nothing since {last.isoformat()}" if last else "nothing seen yet"
    name = speaker.get("name", speaker["key"])
    msg = f"{name} ({speaker['key']}): {since}, {(today - reference).days} days; usual longest gap allows {limit}"
    checked = known.get(speaker["key"])
    if checked and (last is None or checked >= last) and (today - checked).days <= KNOWN_QUIET_DAYS:
        return ("known", f"{msg} (confirmed quiet on {checked.isoformat()})")
    return ("FAIL", msg)


def load_known_quiet(path: Path) -> dict[str, dt.date]:
    known: dict[str, dt.date] = {}
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return known
    for raw in lines:
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        key, date = line.split()[:2]
        known[key] = dt.date.fromisoformat(date)
    return known


# ---------- main ----------

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", default=".")
    ap.add_argument("--now", default=None, help="ISO time with offset (tests)")
    ap.add_argument("--known-quiet", default=str(KNOWN_QUIET))
    args = ap.parse_args(argv)

    repo = Path(args.repo).resolve()
    now = dt.datetime.fromisoformat(args.now) if args.now else dt.datetime.now(dt.timezone.utc)
    today = now.astimezone(NY).date()
    fails: list[str] = []
    notes: list[str] = []

    msg = check_last_run(last_scan_commit(repo), now)
    if msg:
        fails.append(f"daily run: {msg}")

    known = load_known_quiet(Path(args.known_quiet))
    db = repo / "data/fed_chirp.sqlite"
    for speaker in load_current_speakers(repo / "config/speakers.yaml", today):
        found = check_quiet(speaker, seen_dates(db, speaker["key"]), today, known)
        if found and found[0] == "FAIL":
            fails.append(f"quiet source: {found[1]}")
        elif found:
            notes.append(f"known quiet: {found[1]}")

    for line in fails:
        print(f"FAIL  {line}")
    for line in notes:
        print(f"note  {line}")
    if not fails:
        print("ok    daily run landed; no source has gone quiet")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
