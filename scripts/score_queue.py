#!/usr/bin/env python3
"""Work the Claude Duet scoring queue (see src/fed_chirp/scoring/queue_client.py).

  score_queue.py list                         pending prompts, no document text
  score_queue.py show ID                      print one prompt exactly as queued
  score_queue.py submit ID --model LABEL [FILE]
                                              check an answer (JSON from FILE or
                                              stdin) and save it; refuses any
                                              answer that fails the strict checks

The queue folder comes from FED_CHIRP_QUEUE_DIR or --queue.
Exit codes: 0 ok, 1 answer refused, 2 usage error.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from fed_chirp.scoring.queue_client import QueueError, ScoringQueue  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--queue", default=os.environ.get("FED_CHIRP_QUEUE_DIR"))
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list")
    show = sub.add_parser("show")
    show.add_argument("id")
    submit = sub.add_parser("submit")
    submit.add_argument("id")
    submit.add_argument("--model", required=True)
    submit.add_argument("file", nargs="?")
    args = ap.parse_args(argv)
    if not args.queue:
        print("set FED_CHIRP_QUEUE_DIR or pass --queue", file=sys.stderr)
        return 2
    queue = ScoringQueue(Path(args.queue))

    if args.cmd == "list":
        for item in queue.pending():
            print(f"{item['id']}\t{item['kind']}\t{len(item['prompt'])} chars\tqueued {item['queued_at']}")
        return 0

    try:
        if args.cmd == "show":
            sys.stdout.write(queue.load_pending(args.id)["prompt"])
            return 0
        text = Path(args.file).read_text(encoding="utf-8") if args.file else sys.stdin.read()
        try:
            result = json.loads(text)
        except json.JSONDecodeError as exc:
            raise QueueError(f"answer is not valid JSON: {exc}") from exc
        path = queue.submit(args.id, result, args.model)
        print(f"saved {path.name}")
        return 0
    except QueueError as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
