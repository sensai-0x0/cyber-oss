"""Saturday's propose-only protective layer: SQLite checkpoints, ledger, no auto-approval."""

from datetime import UTC, datetime
from pathlib import Path

import pytest

from orchestrator import layer as layer_module
from orchestrator.determinism import state_digest
from orchestrator.layer import build_protective_layer, resume, submit
from orchestrator.policy import load_policy
from orchestrator.state import DeltaEvent
from orchestrator.tests.evidence import staging_attributes


def event(event_id: str, target: str) -> dict:
    return DeltaEvent(
        schema_version="v1",
        event_id=event_id,
        kind="novel",
        source="tlsx",
        target=target,
        observed_at=datetime(2026, 12, 12, tzinfo=UTC),
        fingerprint="e" * 64,
        attributes=staging_attributes(),
    ).model_dump()


CLOCK = datetime(2026, 12, 12, 9, 0, tzinfo=UTC)


def paths(tmp_path: Path) -> dict:
    return {
        "checkpoint_path": tmp_path / "checkpoints.db",
        "ledger_path": tmp_path / "ledger.db",
        "clock": lambda: CLOCK,
    }


def test_layer_refuses_to_start_when_auto_approval_is_on(monkeypatch, tmp_path):
    enabled = {**load_policy(), "auto_approve_narrow": True}
    monkeypatch.setattr(layer_module, "load_policy", lambda: enabled)
    with pytest.raises(RuntimeError, match="propose-only"):
        build_protective_layer(**paths(tmp_path))


def test_every_mitigation_pauses_even_a_narrow_one(tmp_path):
    layer = build_protective_layer(**paths(tmp_path))
    result = submit(layer, event("narrow-1", "198.51.100.7"))
    assert result["policy"]["approved"] is False
    assert result["__interrupt__"][0].value["type"] == "approval_required"


def test_a_paused_decision_survives_a_restart_and_resumes_the_same_way(tmp_path):
    first = build_protective_layer(**paths(tmp_path))
    paused = submit(first, event("broad-1", "10.0.0.0/16"))
    assert paused["__interrupt__"][0].value["broad"] is True
    del first  # simulate the process going away

    restarted = build_protective_layer(**paths(tmp_path))
    resumed = resume(restarted, "broad-1", {"approved": True, "ttl_seconds": 300})
    assert resumed["policy"]["approved"] is True
    assert resumed["policy"]["ttl_seconds"] == 300

    # Same event, same move, same injected ledger clock, separate files: same final state.
    other = tmp_path / "replay"
    other.mkdir()
    fresh = build_protective_layer(**paths(other))
    submit(fresh, event("broad-1", "10.0.0.0/16"))
    again = resume(fresh, "broad-1", {"approved": True, "ttl_seconds": 300})
    assert state_digest(again) == state_digest(resumed)


def test_the_ledger_clock_is_inside_the_proposal_digest(tmp_path):
    """Recorded finding: wall time reaches state through evidence_digest, by design."""
    digests = []
    for minute in (0, 1):
        folder = tmp_path / str(minute)
        folder.mkdir()
        stamp = datetime(2026, 12, 12, 9, minute, tzinfo=UTC)
        layer = build_protective_layer(folder / "c.db", folder / "l.db", clock=lambda s=stamp: s)
        digests.append(submit(layer, event("b", "10.0.0.0/16"))["proposal"]["evidence_digest"])
    assert digests[0] != digests[1]


def test_resume_of_an_unknown_event_is_refused(tmp_path):
    layer = build_protective_layer(**paths(tmp_path))
    with pytest.raises(LookupError, match="no paused decision"):
        resume(layer, "never-seen", {"approved": False})


def test_threads_are_keyed_by_event_id(tmp_path):
    layer = build_protective_layer(**paths(tmp_path))
    submit(layer, event("broad-2", "10.0.0.0/16"))
    state = layer.get_state({"configurable": {"thread_id": "broad-2"}})
    assert state.next == ("approval",)
