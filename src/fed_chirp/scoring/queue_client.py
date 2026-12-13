"""File-queue scoring backend for running Fed Chirp inside a Claude Duet routine.

There is no model API here. The scanner and the scorer are separate steps:

1. The scanner calls ``complete_json(prompt)``. If no answer exists yet, the
   prompt is written to ``<queue>/pending/<id>.json`` and ``ScoringPending``
   is raised. The scanner treats that document as not scored yet: nothing is
   recorded, so the same document is offered again on the next scan.
2. Outside the scanner, the routine scores each pending prompt and submits
   the JSON with ``scripts/score_queue.py submit``. Submission runs the same
   strict checks as step 3 and refuses anything that fails them.
3. On the next scan, ``complete_json`` finds the answer, checks it again
   against the prompt it is answering, and returns the parsed object.

The prompt text is the existing rubric prompt, unchanged. Fetched documents
inside it are untrusted source text; the checks below limit what an answer
can carry, whatever that text said.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import math
import os
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

KIND_SCORE = "score"
KIND_NOTES = "diff_notes"

SCORE_KEYS = {"score", "label", "rationale", "key_quotes"}
LABELS = {"dovish", "neutral", "hawkish", "excluded"}
MAX_RATIONALE_CHARS = 800
MAX_QUOTES = 4
MAX_QUOTE_CHARS = 400
MIN_NOTES, MAX_NOTES = 1, 5
MAX_NOTE_CHARS = 400
MODEL_LABEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,63}$")
_LINK_RE = re.compile(r"(://|\bwww\.|<|>|\[[^\]]*\]\()", re.IGNORECASE)
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

_SCORE_MARKER = "# Document to score\n"
_NOTES_MARKER = "# Statements to compare\n"
_FOMC_HEADERS = ("Document type: FOMC", "Document type: Press Conference Transcript")


class QueueError(RuntimeError):
    """A queue answer is missing fields, malformed, or fails a strict check."""


class ScoringPending(RuntimeError):
    """The prompt was queued; it will be scored before the next scan."""

    def __init__(self, prompt_id: str, path: Path):
        super().__init__(f"scoring pending: {prompt_id} ({path})")
        self.prompt_id = prompt_id
        self.path = path


# ---- prompt identity -------------------------------------------------------

def prompt_id(prompt: str) -> str:
    return hashlib.sha256(prompt.encode("utf-8")).hexdigest()[:32]


def prompt_kind(prompt: str) -> str:
    if _SCORE_MARKER in prompt:
        return KIND_SCORE
    if _NOTES_MARKER in prompt:
        return KIND_NOTES
    raise QueueError("prompt is neither a score prompt nor a diff-notes prompt")


def document_key(prompt: str) -> str:
    """Identity of the document a prompt is about, ignoring its body text.

    A rerun fetches the page again; if the body changed slightly (a footer,
    a timestamp) the full prompt hash changes. The header (speaker, date,
    title, document type, or for diff notes the prior statement's date and
    score) stays the same, so an earlier answer can still be matched. The
    answer is then re-checked against the current body (quotes must still
    appear in it).
    """
    kind = prompt_kind(prompt)
    marker = _SCORE_MARKER if kind == KIND_SCORE else _NOTES_MARKER
    tail = prompt.split(marker, 1)[1]
    header = tail.split("\n---\n", 1)[0]
    return hashlib.sha256(f"{kind}\n{header}".encode("utf-8")).hexdigest()[:32]


def _body_chars(prompt: str) -> int:
    return len(document_body(prompt).strip())


def _similar_size(stored: int | None, current: int | None) -> bool:
    """A fallback answer is reused only if the body it was given is about the
    same size as the body now. Answers saved before this check have no size
    and are still reused."""
    if stored is None or current is None:
        return True
    return abs(stored - current) <= max(200, stored // 4)


def document_body(prompt: str) -> str:
    """The fetched document text inside a score prompt (after the --- line)."""
    tail = prompt.split(_SCORE_MARKER, 1)[1]
    parts = tail.split("\n---\n", 1)
    body = parts[1] if len(parts) == 2 else tail
    end = body.rfind("\n\nReturn ONE JSON object")
    return body[:end] if end != -1 else body


def is_fomc_prompt(prompt: str) -> bool:
    tail = prompt.split(_SCORE_MARKER, 1)[-1]
    head = tail.split("\n---\n", 1)[0]
    return any(h in head for h in _FOMC_HEADERS)


# ---- strict checks ---------------------------------------------------------

def _normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", text)
    text = (text.replace("‘", "'").replace("’", "'")
                .replace("“", '"').replace("”", '"')
                .replace("–", "-").replace("—", "-")
                .replace(" ", " "))
    return re.sub(r"\s+", " ", text).strip().lower()


def _clean_text(value: object, what: str, max_chars: int) -> str:
    if not isinstance(value, str):
        raise QueueError(f"{what} must be a string")
    text = value.strip()
    if not text:
        raise QueueError(f"{what} is empty")
    if len(text) > max_chars:
        raise QueueError(f"{what} is longer than {max_chars} characters")
    if _CONTROL_RE.search(text):
        raise QueueError(f"{what} contains control characters")
    if _LINK_RE.search(text):
        raise QueueError(f"{what} contains a link or markup")
    return text


def _label_for(score: float | None) -> str:
    if score is None:
        return "excluded"
    if score < -0.3:
        return "dovish"
    if score > 0.3:
        return "hawkish"
    return "neutral"


def validate_score_answer(result: object, prompt: str) -> dict:
    """Check a score answer against the rubric's JSON contract and its prompt."""
    if not isinstance(result, dict):
        raise QueueError("answer must be a JSON object")
    keys = set(result)
    if keys != SCORE_KEYS:
        missing, extra = SCORE_KEYS - keys, keys - SCORE_KEYS
        raise QueueError(f"answer keys wrong (missing={sorted(missing)}, extra={sorted(extra)})")

    raw = result["score"]
    if raw is None:
        score = None
    elif isinstance(raw, bool) or not isinstance(raw, (int, float)):
        raise QueueError("score must be a number or null")
    else:
        score = float(raw)
        if not math.isfinite(score) or not -2.0 <= score <= 2.0:
            raise QueueError("score must be between -2.0 and 2.0")
        if abs(round(score, 1) - score) > 1e-9:
            raise QueueError("score allows one decimal place")

    if score is None and is_fomc_prompt(prompt):
        raise QueueError("FOMC documents must receive a numeric score")

    label = result["label"]
    if label not in LABELS:
        raise QueueError(f"label must be one of {sorted(LABELS)}")
    if label != _label_for(score):
        raise QueueError(f"label {label!r} does not agree with score {score!r}")

    rationale = _clean_text(result["rationale"], "rationale", MAX_RATIONALE_CHARS)

    quotes = result["key_quotes"]
    if not isinstance(quotes, list):
        raise QueueError("key_quotes must be a list")
    if score is None and quotes:
        raise QueueError("excluded documents must have no key_quotes")
    if len(quotes) > MAX_QUOTES:
        raise QueueError(f"at most {MAX_QUOTES} key_quotes")
    body = _normalize(document_body(prompt))
    clean_quotes: list[str] = []
    for i, q in enumerate(quotes):
        text = _clean_text(q, f"key_quotes[{i}]", MAX_QUOTE_CHARS)
        if _normalize(text).strip("\"' ") not in body:
            raise QueueError(f"key_quotes[{i}] is not a verbatim passage of the document")
        clean_quotes.append(text)

    return {"score": score, "label": label, "rationale": rationale, "key_quotes": clean_quotes}


def validate_notes_answer(result: object) -> dict:
    if not isinstance(result, dict) or set(result) != {"notes"}:
        raise QueueError("answer must be a JSON object with only a 'notes' key")
    notes = result["notes"]
    if not isinstance(notes, list) or not MIN_NOTES <= len(notes) <= MAX_NOTES:
        raise QueueError(f"notes must be a list of {MIN_NOTES} to {MAX_NOTES} strings")
    return {"notes": [_clean_text(n, f"notes[{i}]", MAX_NOTE_CHARS) for i, n in enumerate(notes)]}


def validate_answer(result: object, prompt: str) -> dict:
    if prompt_kind(prompt) == KIND_SCORE:
        return validate_score_answer(result, prompt)
    return validate_notes_answer(result)


def validate_model_label(model: object) -> str:
    if not isinstance(model, str) or not MODEL_LABEL_RE.match(model):
        raise QueueError("model label must be 1-64 characters of letters, digits, . _ : -")
    return model


# ---- the queue -------------------------------------------------------------

def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


@dataclass
class ScoringQueue:
    root: Path

    @property
    def pending_dir(self) -> Path:
        return self.root / "pending"

    @property
    def answers_dir(self) -> Path:
        return self.root / "answers"

    def enqueue(self, prompt: str) -> Path:
        pid = prompt_id(prompt)
        path = self.pending_dir / f"{pid}.json"
        if not path.exists():
            _write_json(path, {
                "id": pid,
                "kind": prompt_kind(prompt),
                "document_key": document_key(prompt),
                "queued_at": _now(),
                "prompt": prompt,
            })
        return path

    def pending(self) -> list[dict]:
        items = []
        for p in sorted(self.pending_dir.glob("*.json")):
            items.append(json.loads(p.read_text(encoding="utf-8")))
        return items

    def load_pending(self, pid: str) -> dict:
        if not re.fullmatch(r"[0-9a-f]{32}", pid):
            raise QueueError("bad pending id")
        path = self.pending_dir / f"{pid}.json"
        if not path.exists():
            raise QueueError(f"no pending prompt {pid}")
        return json.loads(path.read_text(encoding="utf-8"))

    def submit(self, pid: str, result: object, model: str) -> Path:
        """Check an answer strictly and save it. Refuses anything that fails."""
        item = self.load_pending(pid)
        clean = validate_answer(result, item["prompt"])
        validate_model_label(model)
        path = self.answers_dir / f"{pid}.json"
        _write_json(path, {
            "id": pid,
            "kind": item["kind"],
            "document_key": item["document_key"],
            "model": model,
            "answered_at": _now(),
            "result": clean,
            **({"body_chars": _body_chars(item["prompt"])}
               if item["kind"] == KIND_SCORE else {}),
        })
        (self.pending_dir / f"{pid}.json").unlink()
        return path

    def find_answer(self, prompt: str) -> dict | None:
        exact = self.answers_dir / f"{prompt_id(prompt)}.json"
        if exact.exists():
            return json.loads(exact.read_text(encoding="utf-8"))
        key = document_key(prompt)
        cur_chars = _body_chars(prompt) if prompt_kind(prompt) == KIND_SCORE else None
        matches = []
        for p in self.answers_dir.glob("*.json"):
            data = json.loads(p.read_text(encoding="utf-8"))
            if data.get("document_key") != key:
                continue
            if not _similar_size(data.get("body_chars"), cur_chars):
                # Same header but a very different body: the page was read
                # differently (e.g. a parser fix). Ask again.
                continue
            matches.append(data)
        if not matches:
            return None
        return max(matches, key=lambda d: d.get("answered_at", ""))


@dataclass
class QueueClient:
    """Drop-in for HermesClient: complete_json(prompt) -> dict.

    ``model`` is a placeholder; after each answered call, ``last_model``
    holds the model label stored with that answer, and the scorer records it.
    """

    queue_dir: Path
    model: str = "queue"
    last_model: str | None = field(default=None, init=False)

    @classmethod
    def from_env(cls) -> "QueueClient":
        root = os.environ.get("FED_CHIRP_QUEUE_DIR")
        if not root:
            raise QueueError("FED_CHIRP_QUEUE_DIR must be set for the queue backend")
        return cls(queue_dir=Path(root))

    def complete_json(self, prompt: str) -> dict:
        self.last_model = None
        queue = ScoringQueue(self.queue_dir)
        answer = queue.find_answer(prompt)
        if answer is None:
            path = queue.enqueue(prompt)
            raise ScoringPending(prompt_id(prompt), path)
        # Re-check against THIS prompt: the stored answer may come from an
        # earlier fetch of the same document, and files can be edited.
        clean = validate_answer(answer.get("result"), prompt)
        self.last_model = validate_model_label(answer.get("model"))
        return clean
