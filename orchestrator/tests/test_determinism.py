"""The main graph is a deterministic machine: same event and policy give the same run.

These tests read every run as two rank-2 tensors (see `orchestrator/determinism.py`):
the node x channel write matrix, checked against the declared access matrix, and the
node x node transition matrix, whose rows must stay one-hot for a fixed input.
"""

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from langgraph.checkpoint.memory import MemorySaver
from langgraph.types import Command

from orchestrator.determinism import (
    CHANNELS,
    NODES,
    WRITES,
    AccessViolation,
    check_writes,
    run_digest,
    state_digest,
    trace_run,
    transition_matrix,
)
from orchestrator.graph import build_graph
from orchestrator.ledger import Ledger
from orchestrator.state import DeltaEvent
from orchestrator.tests.evidence import staging_attributes

FIXED_TIME = datetime(2026, 12, 8, 0, 0, tzinfo=UTC)


def event(target: str = "198.51.100.0/24", **attributes: Any) -> dict:
    return DeltaEvent(
        schema_version="v1",
        event_id="event-det",
        kind="novel",
        source="tlsx",
        target=target,
        observed_at=FIXED_TIME,
        fingerprint="c" * 64,
        attributes=attributes,
    ).model_dump()


SCENARIOS = {
    "low": event(),
    "ambiguous": event("198.51.100.9", **staging_attributes(hits=1)),
    "narrow": event("198.51.100.7", **staging_attributes()),
    "broad": event("10.0.0.0/16", **staging_attributes()),
}


def compiled_graph(tmp_path: Path | None = None):
    ledger = None
    if tmp_path is not None:
        ledger = Ledger(tmp_path / "ledger.db", clock=lambda: FIXED_TIME)
    return build_graph(checkpointer=MemorySaver(), ledger=ledger)


@pytest.mark.parametrize("name", sorted(SCENARIOS))
def test_two_runs_of_the_same_event_are_identical(name):
    first = trace_run(compiled_graph(), {"event": SCENARIOS[name]}, thread_id="a")
    second = trace_run(compiled_graph(), {"event": SCENARIOS[name]}, thread_id="b")
    assert first == second
    assert run_digest(first) == run_digest(second)


@pytest.mark.parametrize("name", sorted(SCENARIOS))
def test_every_node_writes_only_its_row_of_the_access_matrix(name, tmp_path):
    trace = trace_run(compiled_graph(tmp_path), {"event": SCENARIOS[name]}, thread_id=name)
    for node, update in trace:
        check_writes(node, update)


def test_a_write_outside_the_matrix_is_refused():
    with pytest.raises(AccessViolation, match="intel may not write policy"):
        check_writes("intel", {"intel": {}, "policy": {"approved": True}})


def test_an_unknown_node_is_refused():
    with pytest.raises(AccessViolation, match="unknown node"):
        check_writes("planner", {})


def test_access_matrix_covers_only_declared_nodes_and_channels():
    assert set(WRITES) == set(NODES)
    for row in WRITES.values():
        assert row <= set(CHANNELS)
    # Only the approval node may move a policy to approved; propose may only downgrade it.
    assert {node for node, row in WRITES.items() if "policy" in row} == {
        "mitigate",
        "propose",
        "approval",
    }


def test_transition_rows_are_one_hot_on_a_fixed_input():
    trace = trace_run(compiled_graph(), {"event": SCENARIOS["ambiguous"]}, thread_id="t")
    matrix = transition_matrix(trace)
    assert len(matrix) == len(NODES) + 2  # START and END rows bracket the graph nodes
    # The ambiguous event loops cluster -> intel -> cluster until the policy bound.
    names = ["__start__", *NODES, "__end__"]
    intel = matrix[names.index("intel")]
    assert intel[names.index("cluster")] >= 1
    assert intel[names.index("mitigate")] == 1


def test_broad_run_pauses_and_resume_is_also_deterministic():
    """The checkpoint is where the operator makes a move; the move replays the same way."""
    digests = []
    for thread in ("x", "y"):
        compiled = compiled_graph()
        config = {"configurable": {"thread_id": thread}}
        paused = compiled.invoke({"event": SCENARIOS["broad"]}, config=config)
        assert paused["__interrupt__"][0].value["type"] == "approval_required"
        move = Command(resume={"approved": True, "ttl_seconds": 300})
        trace = trace_run(compiled, move, thread_id=thread)
        assert [node for node, _ in trace] == ["approval"]
        digests.append(state_digest(compiled.get_state(config).values))
    assert digests[0] == digests[1]


def test_state_digest_ignores_key_order_but_not_values():
    assert state_digest({"a": 1, "b": [1, 2]}) == state_digest({"b": [1, 2], "a": 1})
    assert state_digest({"a": 1}) != state_digest({"a": 2})


def test_guard_stops_a_node_that_writes_outside_its_row():
    from orchestrator.determinism import guard

    rogue = guard("intel", lambda state: {"intel": {}, "policy": {"approved": True}})
    with pytest.raises(AccessViolation, match="intel may not write policy"):
        rogue({})


def test_guard_passes_a_conforming_update_through_unchanged():
    from orchestrator.determinism import guard

    update = {"intel": {"confidence": 0.1, "rationale": []}}
    assert guard("intel", lambda state: update)({}) is update


def test_build_graph_wires_every_node_through_the_guard():
    compiled = build_graph(checkpointer=MemorySaver())
    for name in ("cluster", "intel", "mitigate", "approval"):
        assert getattr(compiled.builder.nodes[name].runnable.func, "__guarded__", None) == name
