#!/usr/bin/env python3
"""Fed Chirp source check: fail loudly when a source silently returns nothing.

The scanner swallows source failures on purpose (one bank's outage must not
stop the run), and feedparser returns an empty feed instead of raising when
the network refuses a host. So a blocked host looks exactly like "no new
speeches". This check makes that visible.

Usage (after ops/duet/setup.sh, with ops/duet/env.sh sourced):
    "$FC_VENV/bin/python" -I ops/duet/source_check.py \
        --repo . [--scan-log PATH] [--json OUT]

Checks
  1. Every RSS feed a current speaker or the FOMC uses: HTTP 200 and at least
     one entry.
  2. Every regional bank listing page (plain HTML and browser-rendered):
     at least one speech link, no exception.
  3. Futures prices in the database are recent (the scan refreshes them).
  4. If --scan-log is given: failures the scan logged, except documents
     listed in known_failures.txt (known, permanent, reported as known).

Exit 0: all sources answered. Exit 1: at least one FAIL (details printed).
Read-only: no scoring, no database writes, no email.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sqlite3
import sys
from pathlib import Path

FUTURES_MAX_AGE_DAYS = 4  # covers a weekend plus a market holiday

# A scan log line written by the scanner itself (not a traceback line).
_LOG_LINE_RE = re.compile(r"^\d{4}-\d\d-\d\d [\d:,]+ (ERROR|WARNING) fed_chirp: (?P<msg>.*)$")
# Messages that mean a source or a document could not be read. Ordinary
# verdicts ("rubric excluded", "skip score: too_short") are not failures.
_LOG_FAIL_RE = re.compile(r"failed", re.IGNORECASE)
_FETCH_URL_RE = re.compile(r"fetch failed: (?P<url>\S+)")
KNOWN_FAILURES = Path(__file__).with_name("known_failures.txt")


def _known_failures() -> set[str]:
    try:
        lines = KNOWN_FAILURES.read_text(encoding="utf-8").splitlines()
    except OSError:
        return set()
    return {ln.strip() for ln in lines if ln.strip() and not ln.lstrip().startswith("#")}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", default=".")
    ap.add_argument("--scan-log", default=None)
    ap.add_argument("--json", dest="json_out", default=None)
    ap.add_argument("--no-browser", action="store_true",
                    help="skip the browser-rendered bank listings")
    args = ap.parse_args()

    repo = Path(args.repo).resolve()
    sys.path.insert(0, str(repo / "src"))
    import feedparser  # noqa: E402
    from fed_chirp.fetchers import fomc as fomc_fetch  # noqa: E402
    from fed_chirp.fetchers.federalreserve import load_speakers  # noqa: E402
    from fed_chirp.fetchers.regional import PARSERS, PlaywrightContext  # noqa: E402

    today = dt.date.today()
    speakers = [s for s in load_speakers(repo / "config/speakers.yaml") if s.is_current(today)]
    results: list[dict] = []

    def record(source: str, ok: bool, detail: str) -> None:
        results.append({"source": source, "ok": ok, "detail": detail})
        print(f"{'ok  ' if ok else 'FAIL'}  {source}: {detail}", flush=True)

    # 1. RSS feeds (deduplicated: Atlanta's feed serves two roster entries)
    feeds: dict[str, str] = {fomc_fetch.PRESS_MONETARY_RSS: "FOMC press feed"}
    for sp in speakers:
        if sp.rss and sp.source in ("frb_board", "regional_rss_html"):
            feeds.setdefault(sp.rss, sp.key)
    for url, who in feeds.items():
        try:
            parsed = feedparser.parse(url, agent="FedChirp-SourceCheck/1")
            status = parsed.get("status")
            n = len(parsed.entries)
            if status == 200 and n > 0:
                record(who, True, f"feed {n} entries")
            else:
                why = parsed.get("bozo_exception")
                record(who, False, f"feed status {status}, {n} entries"
                       + (f" ({type(why).__name__})" if why else ""))
        except Exception as exc:  # pragma: no cover - feedparser rarely raises
            record(who, False, f"feed error {type(exc).__name__}")

    # 2. Bank listing pages
    html_sp = [s for s in speakers if s.source == "regional_html" and s.key in PARSERS]
    js_sp = [s for s in speakers if s.source == "regional_js" and s.key in PARSERS]

    def check_listing(sp, pw=None) -> None:
        try:
            refs = PARSERS[sp.key].discover(sp, None, pw=pw)
            if refs:
                newest = max(r.pub_date for r in refs)
                record(sp.key, True, f"listing {len(refs)} links, newest {newest}")
            else:
                record(sp.key, False, "listing returned no speech links")
        except Exception as exc:
            record(sp.key, False, f"listing error {type(exc).__name__}: {str(exc)[:160]}")

    for sp in html_sp:
        check_listing(sp)
    if js_sp and not args.no_browser:
        try:
            with PlaywrightContext() as pw:
                for sp in js_sp:
                    check_listing(sp, pw)
        except Exception as exc:
            record("browser", False, f"could not start browser: {type(exc).__name__}: {str(exc)[:160]}")

    # 3. Futures freshness
    db_path = repo / "data/fed_chirp.sqlite"
    try:
        with sqlite3.connect(f"file:{db_path}?mode=ro", uri=True) as conn:
            latest = conn.execute("SELECT MAX(settle_date) FROM futures_settlements").fetchone()[0]
        if latest is None:
            record("futures", False, "no futures prices stored")
        else:
            age = (today - dt.date.fromisoformat(latest)).days
            record("futures", age <= FUTURES_MAX_AGE_DAYS, f"latest settlement {latest} ({age}d old)")
    except Exception as exc:
        record("futures", False, f"database error {type(exc).__name__}")

    # 4. Scan log
    if args.scan_log:
        try:
            lines = Path(args.scan_log).read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError as exc:
            record("scan log", False, f"cannot read log ({type(exc).__name__})")
            lines = None
        if lines is not None:
            known = _known_failures()
            bad, seen_known = [], 0
            for ln in lines:
                m = _LOG_LINE_RE.match(ln)
                if not m or not _LOG_FAIL_RE.search(m["msg"]):
                    continue
                u = _FETCH_URL_RE.search(m["msg"])
                if u and u["url"] in known:
                    seen_known += 1
                    continue
                bad.append(m["msg"])
            for msg in bad[:15]:
                record("scan log", False, msg[:220])
            if len(bad) > 15:
                record("scan log", False, f"...and {len(bad) - 15} more failure lines")
            if not bad:
                record("scan log", True, f"no new failures ({seen_known} known, listed in known_failures.txt)")

    failed = [r for r in results if not r["ok"]]
    print(f"\n{len(results) - len(failed)} ok, {len(failed)} failed")
    if args.json_out:
        Path(args.json_out).write_text(json.dumps(results, indent=1), encoding="utf-8")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
