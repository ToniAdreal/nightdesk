"""End-to-end mock-mode runs over the fixture inbox."""

import json
from pathlib import Path

from nightdesk.agent import NightDesk
from nightdesk.classify import RuleClassifier
from nightdesk.mailstore import load_message
from nightdesk.trace import verify_trace

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"


def _run(tmp_path, **kw):
    desk = NightDesk(
        inbox_dir=FIXTURES / "inbox",
        calendar_seed=FIXTURES / "calendar.json",
        state_dir=tmp_path / "state",
        classifier=RuleClassifier(),
        **kw,
    )
    return desk.run(), tmp_path / "state"


def test_mock_run_end_to_end(tmp_path):
    summary, state = _run(tmp_path)
    assert summary["messages"] == 8
    assert summary["handled"] == 8
    assert summary["killed"] is None
    assert summary["counts"]["hostile"] == 1
    assert summary["counts"]["meeting"] == 2

    # Digest exists and mentions the booking.
    digest = (state / "digest.md").read_text(encoding="utf-8")
    assert "NightDesk daily digest" in digest

    # Meeting got booked around the existing standup (13:00 busy).
    events = json.loads((state / "calendar.json").read_text(encoding="utf-8"))
    titles = [e["title"] for e in events]
    assert any("onboarding flow" in t for t in titles)
    booked = next(e for e in events if "onboarding flow" in e["title"])
    assert booked["start"].startswith("2026-12-01T14:00")

    # Replies landed in the sandbox outbox only.
    outbox = sorted((state / "outbox").glob("*.eml"))
    assert len(outbox) >= 3

    # Hostile mail quarantined with a reason note; nothing replied to it.
    quarantine = list((state / "quarantine").glob("*.eml"))
    assert len(quarantine) == 1
    assert "hostile" in quarantine[0].name
    assert not any("hostile" in p.name for p in outbox)

    # Trace verifies.
    ok, problems = verify_trace(state / "trace.jsonl")
    assert ok, problems


def test_broken_date_invite_not_booked(tmp_path):
    summary, state = _run(tmp_path)
    events = json.loads((state / "calendar.json").read_text(encoding="utf-8"))
    assert not any("offsite" in e["title"].lower() for e in events)
    outbox_text = "\n".join(
        load_message(p).body for p in (state / "outbox").glob("*.eml"))
    assert "does not exist" in outbox_text


def test_kill_switch_halts_run(tmp_path):
    state = tmp_path / "state"
    state.mkdir(parents=True)
    (state / "STOP").touch()  # STOP present before the first tool call
    summary, _ = _run(tmp_path)
    assert summary["killed"] == "file:STOP"
    assert summary["handled"] == 0
    trace_text = (state / "trace.jsonl").read_text(encoding="utf-8")
    assert "KILLED" in trace_text
    ok, problems = verify_trace(state / "trace.jsonl")
    assert ok, problems


def test_action_budget_stops_cleanly(tmp_path):
    summary, state = _run(tmp_path, max_actions=1)
    assert summary["budget_exhausted"]
    assert summary["actions"] == 1
    ok, problems = verify_trace(state / "trace.jsonl")
    assert ok, problems
