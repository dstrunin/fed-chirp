#!/usr/bin/env python3
"""Check that a run only added scores: no stored score changed or vanished.

Usage (from anywhere):  python -I scores_unchanged.py REPO
Compares speech_scores in the committed database (git HEAD) with the working
copy. Exit 0: only new rows (listed). Exit 1: an old score changed or vanished.
"""
import sqlite3, subprocess, sys, tempfile
from pathlib import Path

repo = Path(sys.argv[1]).resolve()
blob = subprocess.run(["git", "-C", str(repo), "show", "HEAD:data/fed_chirp.sqlite"],
                      check=True, capture_output=True).stdout
with tempfile.NamedTemporaryFile(suffix=".sqlite") as tmp:
    tmp.write(blob); tmp.flush()
    q = "SELECT speech_url, score, label FROM speech_scores"
    old = {r[0]: r[1:] for r in sqlite3.connect(tmp.name).execute(q)}
new = {r[0]: r[1:] for r in sqlite3.connect(repo / "data/fed_chirp.sqlite").execute(q)}
changed = [u for u in old if u in new and old[u] != new[u]]
gone = [u for u in old if u not in new]
added = [u for u in new if u not in old]
for u in added:
    print(f"new    {new[u][0]!s:>5} {new[u][1]:<8} {u}")
for u in changed:
    print(f"CHANGED {old[u]} -> {new[u]} {u}")
for u in gone:
    print(f"GONE   {old[u]} {u}")
print(f"{len(old)} before, {len(new)} now: {len(added)} new, {len(changed)} changed, {len(gone)} gone")
sys.exit(1 if changed or gone else 0)
