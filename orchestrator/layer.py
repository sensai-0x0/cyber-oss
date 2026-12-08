"""The propose-only protective layer: the deterministic graph wired for a real deployment.

Chosen by Sunyata on 2026-12-08 for 2026-12-12 (ADR 0008; resolves the P2.2 backend
checkpoint in favour of SQLite). Events are triaged, scored and recorded in the ledger;
every mitigation pauses for the operator's move. Nothing is applied: `enforcerd` is not
called from here, and the layer refuses to start if `policy.yaml: auto_approve_narrow`
is on.
"""

from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

from langgraph.types import Command

from orchestrator.graph import build_durable_graph
from orchestrator.policy import load_policy


def build_protective_layer(
    checkpoint_path: str | Path,
    ledger_path: str | Path,
    clock: Callable[[], datetime] | None = None,
) -> Any:
    """Compile the graph with SQLite checkpoints and the hash-chained ledger.

    The ledger stamps each record with `clock` (wall time by default), and that stamp is
    inside the proposal's `evidence_digest`. A replay is bit-identical only when it
    injects the clock the original run recorded.
    """
    if load_policy().get("auto_approve_narrow", False):
        raise RuntimeError("protective layer is propose-only; auto_approve_narrow must be false")
    return build_durable_graph(checkpoint_path, ledger_path, clock=clock)


def _config(event_id: str) -> dict[str, Any]:
    # One thread per event: a pause on one event never blocks another (defender islands).
    return {"configurable": {"thread_id": event_id}}


def submit(layer: Any, event: dict[str, Any]) -> dict[str, Any]:
    """Run one event to its end or to the operator's checkpoint."""
    result: dict[str, Any] = layer.invoke({"event": event}, config=_config(event["event_id"]))
    return result


def resume(layer: Any, event_id: str, move: Any) -> dict[str, Any]:
    """Apply the operator's move to a paused event. The move is validated by `parse_move`."""
    config = _config(event_id)
    if not layer.get_state(config).next:
        raise LookupError(f"no paused decision for event {event_id}")
    result: dict[str, Any] = layer.invoke(Command(resume=move), config=config)
    return result
