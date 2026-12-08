"""The operator's move at the checkpoint is a closed set, and anything else fails closed.

The resume payload is the only free input to the main graph (ADR 0008). A malformed
move must never approve: `bool("false")` is True, so truthiness is not a check.
"""

from datetime import UTC, datetime
from typing import Any

import pytest
from langgraph.checkpoint.memory import MemorySaver
from langgraph.types import Command

from orchestrator.graph import build_graph
from orchestrator.policy import INVALID_MOVE_REASON, apply_decision, parse_move
from orchestrator.state import DeltaEvent
from orchestrator.tests.evidence import staging_attributes

CONFIG = {
    "default_ttl_seconds": 900,
    "min_approved_ttl_seconds": 60,
    "max_approved_ttl_seconds": 86400,
}
BASE = {"action": "mitigate", "action_id": "mit-1", "approved": False, "ttl_seconds": 900}


@pytest.mark.parametrize(
    ("move", "expected"),
    [
        ({"approved": True}, {"approved": True}),
        ({"approved": True, "ttl_seconds": 300}, {"approved": True, "ttl_seconds": 300}),
        ({"approved": False}, {"approved": False}),
    ],
)
def test_legal_moves_parse(move, expected):
    assert parse_move(move) == expected


@pytest.mark.parametrize(
    "move",
    [
        None,
        "approve",
        ["approved", True],
        {},
        {"approved": "false"},
        {"approved": "true"},
        {"approved": 1},
        {"approved": True, "ttl_seconds": "300"},
        {"approved": True, "ttl_seconds": 300.5},
        {"approved": True, "ttl_seconds": True},
        {"approved": True, "ttl_seconds": 0},
        {"approved": True, "ttl_seconds": -5},
        {"approved": True, "broad": False},
        {"approved": True, "target": "0.0.0.0/0"},
    ],
)
def test_illegal_moves_are_refused(move: Any):
    assert parse_move(move) is None


@pytest.mark.parametrize("move", [{"approved": "false"}, {"approved": True, "ttl_seconds": "x"}])
def test_an_illegal_move_fails_closed_to_observe(move):
    result = apply_decision(BASE, move, CONFIG)
    assert result["action"] == "observe"
    assert result["approved"] is False
    assert result["ttl_seconds"] == 0
    assert result["reason"] == INVALID_MOVE_REASON


def test_a_string_false_cannot_approve_a_broad_action_through_the_graph():
    compiled = build_graph(checkpointer=MemorySaver())
    config = {"configurable": {"thread_id": "forged-move"}}
    value = DeltaEvent(
        schema_version="v1",
        event_id="event-move",
        kind="novel",
        source="tlsx",
        target="10.0.0.0/16",
        observed_at=datetime(2026, 12, 8, tzinfo=UTC),
        fingerprint="d" * 64,
        attributes=staging_attributes(),
    ).model_dump()
    paused = compiled.invoke({"event": value}, config=config)
    assert paused["__interrupt__"][0].value["type"] == "approval_required"
    resumed = compiled.invoke(Command(resume={"approved": "false"}), config=config)
    assert resumed["policy"]["approved"] is False
    assert resumed["policy"]["action"] == "observe"
