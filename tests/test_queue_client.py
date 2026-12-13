"""Tests for the Claude Duet file-queue scoring backend. No network or model calls."""

from __future__ import annotations

import datetime as dt
import json
import subprocess
import sys
from contextlib import nullcontext
from pathlib import Path

import pytest
from click.testing import CliRunner

from fed_chirp import cli
from fed_chirp.analysis import health
from fed_chirp.fetchers import fomc
from fed_chirp.scoring import backend, diff_notes, scorer
from fed_chirp.scoring.hermes_client import HermesClient
from fed_chirp.scoring.queue_client import (
    QueueClient,
    QueueError,
    ScoringPending,
    ScoringQueue,
    document_body,
    document_key,
    prompt_kind,
    validate_notes_answer,
    validate_score_answer,
)
from fed_chirp.storage.db import Database

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "score_queue.py"
BODY = (
    "Inflation has come down a great deal. I believe further easing may be "
    "appropriate in coming months if labor-market softening continues. "
    "Risks are now weighted to the employment side of our mandate."
)
GOOD = {
    "score": -0.8,
    "label": "dovish",
    "rationale": "Signals openness to further easing as labor risks rise.",
    "key_quotes": ["further easing may be appropriate", "weighted to the employment side"],
}


def score_prompt(body=BODY, doc_type="speech", title="Outlook"):
    captured = {}

    class Capture:
        model = "capture"

        def complete_json(self, prompt):
            captured["prompt"] = prompt
            return dict(GOOD) if doc_type == "speech" else {**GOOD, "key_quotes": []}

    scorer.score_speech("Jane Doe", "Governor", dt.date(2026, 12, 1), title, body,
                        doc_type=doc_type, client=Capture())
    return captured["prompt"]


def score(client, body=BODY, doc_type="speech"):
    return scorer.score_speech("Jane Doe", "Governor", dt.date(2026, 12, 1), "Outlook", body,
                               doc_type=doc_type, client=client)


# ---- round trip -----------------------------------------------------------

def test_first_call_queues_exact_prompt_then_answer_is_used(tmp_path):
    client = QueueClient(tmp_path)
    with pytest.raises(ScoringPending) as info:
        score(client)
    queue = ScoringQueue(tmp_path)
    [item] = queue.pending()
    assert item["kind"] == "score"
    assert item["prompt"] == score_prompt()

    queue.submit(info.value.prompt_id, GOOD, model="claude-duet")
    assert queue.pending() == []
    result = score(client)
    assert result.score == -0.8
    assert result.label == "dovish"
    assert result.key_quotes == GOOD["key_quotes"]
    assert result.model == "claude-duet"


def test_queued_prompt_matches_what_hermes_would_receive(tmp_path, monkeypatch):
    seen = {}

    def fake_run(cmd, **kwargs):
        seen["prompt"] = cmd[-1]
        return subprocess.CompletedProcess(cmd, 0, json.dumps(GOOD), "")

    monkeypatch.setattr(subprocess, "run", fake_run)
    score(HermesClient())
    with pytest.raises(ScoringPending):
        score(QueueClient(tmp_path))
    assert ScoringQueue(tmp_path).pending()[0]["prompt"] == seen["prompt"]


def test_rubric_excluded_null_score_round_trips(tmp_path):
    client = QueueClient(tmp_path)
    with pytest.raises(ScoringPending) as info:
        score(client)
    excluded = {"score": None, "label": "excluded",
                "rationale": "The speech is about payments modernization.", "key_quotes": []}
    ScoringQueue(tmp_path).submit(info.value.prompt_id, excluded, model="claude-duet")
    result = score(client)
    assert result.score is None and result.label == "excluded"


def test_diff_notes_round_trip(tmp_path):
    client = QueueClient(tmp_path)
    kwargs = dict(prior_body="Rates held.", prior_date=dt.date(2026, 10, 28), prior_score=0.2,
                  current_body="Rates cut.", current_date=dt.date(2026, 12, 9), current_score=-0.5,
                  client=client)
    with pytest.raises(ScoringPending) as info:
        diff_notes.annotate_statement_diff(**kwargs)
    queue = ScoringQueue(tmp_path)
    assert queue.pending()[0]["kind"] == "diff_notes"
    queue.submit(info.value.prompt_id, {"notes": ["**'held' to 'cut'**: policy eased, *dovish*."]},
                 model="claude-duet")
    assert diff_notes.annotate_statement_diff(**kwargs) == ["**'held' to 'cut'**: policy eased, *dovish*."]


# ---- strict checks -------------------------------------------------------

@pytest.mark.parametrize("change, message", [
    ({"extra": 1}, "keys wrong"),
    ({"score": 2.5, "label": "hawkish"}, "between"),
    ({"score": 0.85, "label": "hawkish"}, "one decimal"),
    ({"score": True}, "number or null"),
    ({"score": "1.0"}, "number or null"),
    ({"score": float("nan")}, "between"),
    ({"label": "hawkish"}, "does not agree"),
    ({"label": "very dovish"}, "one of"),
    ({"rationale": ""}, "empty"),
    ({"rationale": "See https://example.com for details."}, "link"),
    ({"rationale": "Dovish. <script>x</script>"}, "link"),
    ({"rationale": "x" * 801}, "longer"),
    ({"key_quotes": "further easing"}, "must be a list"),
    ({"key_quotes": ["the Fed will hike by 75bp"]}, "verbatim"),
    ({"key_quotes": ["a", "b", "c", "d", "e"]}, "at most"),
])
def test_score_answer_rejections(change, message):
    answer = {**GOOD, **change}
    with pytest.raises(QueueError, match=message):
        validate_score_answer(answer, score_prompt())


def test_missing_key_is_rejected():
    answer = dict(GOOD)
    del answer["key_quotes"]
    with pytest.raises(QueueError, match="keys wrong"):
        validate_score_answer(answer, score_prompt())


def test_quotes_tolerate_curly_quotes_and_whitespace():
    prompt = score_prompt(body=BODY.replace("I believe", "I’m confident"))
    answer = {**GOOD, "key_quotes": ["I'm  confident further easing", "“weighted to the employment side”"]}
    assert validate_score_answer(answer, prompt)["key_quotes"]


def test_quotes_must_come_from_the_body_not_the_rubric():
    answer = {**GOOD, "key_quotes": ["Strongly hawkish: explicit advocacy for tighter policy"]}
    with pytest.raises(QueueError, match="verbatim"):
        validate_score_answer(answer, score_prompt())


def test_excluded_must_have_null_score_and_no_quotes():
    prompt = score_prompt()
    with pytest.raises(QueueError, match="no key_quotes"):
        validate_score_answer({**GOOD, "score": None, "label": "excluded"}, prompt)


def test_fomc_documents_cannot_be_excluded():
    prompt = score_prompt(doc_type="fomc_statement")
    excluded = {"score": None, "label": "excluded", "rationale": "Not policy.", "key_quotes": []}
    with pytest.raises(QueueError, match="FOMC"):
        validate_score_answer(excluded, prompt)
    presser = score_prompt(doc_type="fomc_presser")
    with pytest.raises(QueueError, match="FOMC"):
        validate_score_answer(excluded, presser)


@pytest.mark.parametrize("answer", [
    {"notes": []},
    {"notes": ["a"] * 6},
    {"notes": "one note"},
    {"notes": ["ok"], "score": 1},
    {"notes": ["see www.example.com"]},
    ["notes"],
])
def test_notes_answer_rejections(answer):
    with pytest.raises(QueueError):
        validate_notes_answer(answer)


def test_submit_refuses_bad_answer_and_keeps_pending(tmp_path):
    with pytest.raises(ScoringPending) as info:
        score(QueueClient(tmp_path))
    queue = ScoringQueue(tmp_path)
    with pytest.raises(QueueError):
        queue.submit(info.value.prompt_id, {**GOOD, "score": 3.0}, model="claude-duet")
    assert len(queue.pending()) == 1
    assert not list(queue.answers_dir.glob("*.json"))


@pytest.mark.parametrize("label", ["", "has space", "x" * 65, "../etc", "-leading"])
def test_submit_refuses_bad_model_label(tmp_path, label):
    with pytest.raises(ScoringPending) as info:
        score(QueueClient(tmp_path))
    with pytest.raises(QueueError, match="model label"):
        ScoringQueue(tmp_path).submit(info.value.prompt_id, GOOD, model=label)


def test_bad_pending_id_is_refused(tmp_path):
    with pytest.raises(QueueError):
        ScoringQueue(tmp_path).load_pending("../../answers/x")


def test_tampered_answer_on_disk_fails_closed(tmp_path):
    client = QueueClient(tmp_path)
    with pytest.raises(ScoringPending) as info:
        score(client)
    queue = ScoringQueue(tmp_path)
    path = queue.submit(info.value.prompt_id, GOOD, model="claude-duet")
    data = json.loads(path.read_text())
    data["result"]["score"] = 2.0
    path.write_text(json.dumps(data))
    with pytest.raises(QueueError, match="does not agree"):
        score(client)


# ---- refetch with small body changes -------------------------------------

def test_answer_survives_small_body_change_on_refetch(tmp_path):
    client = QueueClient(tmp_path)
    with pytest.raises(ScoringPending) as info:
        score(client)
    ScoringQueue(tmp_path).submit(info.value.prompt_id, GOOD, model="claude-duet")
    result = score(client, body=BODY + "\n\nLast updated December 2, 2026.")
    assert result.score == -0.8


def test_refetched_body_without_the_quotes_is_refused(tmp_path):
    client = QueueClient(tmp_path)
    with pytest.raises(ScoringPending) as info:
        score(client)
    ScoringQueue(tmp_path).submit(info.value.prompt_id, GOOD, model="claude-duet")
    other = " ".join(["An entirely different text about payments."] * (len(BODY) // 44 + 1))
    with pytest.raises(QueueError, match="verbatim"):
        score(client, body=other[: len(BODY)])


def test_answer_for_a_much_different_body_is_not_reused(tmp_path):
    # An answer given when the page was misread (e.g. the site menu) must not
    # be reused once the parser reads the real, much longer speech.
    client = QueueClient(tmp_path)
    menu = "We serve the American people as part of the US central bank. " * 8
    with pytest.raises(ScoringPending) as info:
        score(client, body=menu)
    excluded = {"score": None, "label": "excluded",
                "rationale": "Site navigation text, not a speech.", "key_quotes": []}
    ScoringQueue(tmp_path).submit(info.value.prompt_id, excluded, model="claude-duet")
    with pytest.raises(ScoringPending):
        score(client, body=BODY * 6)


def test_document_key_and_body_helpers():
    a, b = score_prompt(), score_prompt(body=BODY + " More.")
    assert document_key(a) == document_key(b)
    assert document_key(a) != document_key(score_prompt(title="Other title"))
    assert document_body(a).strip() == BODY
    assert prompt_kind(a) == "score"


# ---- backend selection ---------------------------------------------------

def test_backend_defaults_to_hermes(monkeypatch):
    monkeypatch.delenv("FED_CHIRP_LLM_BACKEND", raising=False)
    assert isinstance(backend.client_from_env(), HermesClient)


def test_backend_queue_needs_dir(monkeypatch, tmp_path):
    monkeypatch.setenv("FED_CHIRP_LLM_BACKEND", "queue")
    monkeypatch.delenv("FED_CHIRP_QUEUE_DIR", raising=False)
    with pytest.raises(QueueError):
        backend.client_from_env()
    monkeypatch.setenv("FED_CHIRP_QUEUE_DIR", str(tmp_path))
    assert isinstance(backend.client_from_env(), QueueClient)


def test_backend_rejects_unknown(monkeypatch):
    monkeypatch.setenv("FED_CHIRP_LLM_BACKEND", "api")
    with pytest.raises(ValueError):
        backend.client_from_env()


# ---- queue script --------------------------------------------------------

def run_script(tmp_path, *args, stdin=""):
    return subprocess.run([sys.executable, "-I", str(SCRIPT), "--queue", str(tmp_path), *args],
                          input=stdin, capture_output=True, text=True)


def test_script_list_show_submit(tmp_path):
    with pytest.raises(ScoringPending) as info:
        score(QueueClient(tmp_path))
    pid = info.value.prompt_id
    listed = run_script(tmp_path, "list")
    assert listed.returncode == 0 and pid in listed.stdout
    assert "further easing" not in listed.stdout  # no document text in the listing
    shown = run_script(tmp_path, "show", pid)
    assert shown.stdout == score_prompt()
    refused = run_script(tmp_path, "submit", pid, "--model", "claude-duet",
                         stdin=json.dumps({**GOOD, "label": "hawkish"}))
    assert refused.returncode == 1 and "refused" in refused.stderr
    bad_json = run_script(tmp_path, "submit", pid, "--model", "claude-duet", stdin="Sure! {")
    assert bad_json.returncode == 1
    saved = run_script(tmp_path, "submit", pid, "--model", "claude-duet", stdin=json.dumps(GOOD))
    assert saved.returncode == 0, saved.stderr
    assert run_script(tmp_path, "list").stdout == ""


# ---- two-pass scan through the real CLI ----------------------------------

DAY = dt.date(2026, 10, 28)
NOW = dt.datetime(2026, 10, 31, 12, tzinfo=dt.timezone.utc)


def fomc_ref(kind):
    return fomc.FomcRef(f"https://example.com/{DAY}/{kind}", kind,
                        "powell" if kind == fomc.DOC_PRESSER else "fomc", DAY, kind)


def test_two_pass_scan_queues_then_records_answers(monkeypatch, tmp_path):
    real_check = health.check_fomc
    monkeypatch.setattr(health, "check_fomc",
                        lambda *a, **k: real_check(*a, **{**k, "now": NOW}))
    db = Database(tmp_path / "test.sqlite")
    db.upsert_meeting(DAY, True)
    db.upsert_meeting(dt.date(2026, 12, 9), True)
    refs = [fomc_ref(fomc.DOC_STATEMENT), fomc_ref(fomc.DOC_PRESSER)]
    queue_dir = tmp_path / "queue"
    monkeypatch.setenv("FED_CHIRP_LLM_BACKEND", "queue")
    monkeypatch.setenv("FED_CHIRP_QUEUE_DIR", str(queue_dir))
    monkeypatch.setattr(cli, "Database", lambda path: db)
    monkeypatch.setattr(cli, "load_speakers", lambda path: [])
    monkeypatch.setattr(cli, "maybe_playwright", lambda speakers: nullcontext(None))
    monkeypatch.setattr(cli, "discover", lambda *a, **k: [])
    monkeypatch.setattr(cli.fomc_fetch, "discover", lambda **k: refs)
    monkeypatch.setattr(cli, "_refresh_futures_and_calendar", lambda db: None)
    monkeypatch.setattr(cli, "_refresh_market_reactions", lambda db: None)
    monkeypatch.setattr(cli, "_build_futures_context", lambda db: None)
    monkeypatch.setattr(cli, "DEFAULT_DASHBOARD", tmp_path / "index.html")
    sent = []
    monkeypatch.setattr(cli, "send_alerts", lambda alerts, **k: sent.append(alerts))
    monkeypatch.setattr(cli.fomc_fetch, "fetch_doc", lambda r: fomc.FomcDoc(
        r.url, r.doc_type, r.speaker_key, r.pub_date, r.title,
        "The Committee decided to maintain the target range. Inflation remains somewhat elevated."))

    first = CliRunner().invoke(cli.cli, ["scan", "--dry-run"])
    assert first.exit_code == 2, first.output  # FOMC incomplete until scored
    assert not db.has_score(refs[0].url)
    queue = ScoringQueue(queue_dir)
    pending = queue.pending()
    assert len(pending) == 2
    for item in pending:
        queue.submit(item["id"], {"score": 0.4, "label": "hawkish",
                                  "rationale": "Holds rates and stresses elevated inflation.",
                                  "key_quotes": ["Inflation remains somewhat elevated"]},
                     model="claude-duet")

    second = CliRunner().invoke(cli.cli, ["scan", "--dry-run"])
    assert second.exit_code == 0, second.output
    for r in refs:
        stored = db.get_score(r.url)
        assert stored.score == 0.4
        assert stored.model == "claude-duet"
    assert queue.pending() == []
