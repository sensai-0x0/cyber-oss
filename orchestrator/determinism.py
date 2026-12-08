"""Rank-2 views of the main graph, so a run can be checked and replayed bit for bit.

The graph's memory is a matrix. Rows are nodes, columns are `GraphState` channels.
`WRITES` declares which cells may be written: it is a Lampson access matrix, the same
object a security reviewer draws for subjects and objects, applied to the graph's own
memory. A node that writes outside its row is a privilege escalation inside the graph.

Control flow is a second matrix: node x node hand-off counts for one run. For a fixed
event and policy every row is one-hot after deduplication, which is what "deterministic
main graph" means here. Nothing in this module does I/O or reads the clock.
"""

import hashlib
import json
from collections.abc import Callable, Iterable, Mapping
from typing import Any

NODES: tuple[str, ...] = ("cluster", "intel", "mitigate", "propose", "approval", "record")
CHANNELS: tuple[str, ...] = ("event", "cluster", "intel", "policy", "proposal", "cycles")

# One row per node. `propose` may write policy only to downgrade it when the ledger
# append fails (ADR 0005); `record` writes nothing. Widening a row is a trust-boundary
# change and needs an ADR (CLAUDE.md, change boundaries).
WRITES: Mapping[str, frozenset[str]] = {
    "cluster": frozenset({"cluster", "cycles"}),
    "intel": frozenset({"intel"}),
    "mitigate": frozenset({"policy"}),
    "propose": frozenset({"proposal", "policy"}),
    "approval": frozenset({"policy"}),
    "record": frozenset(),
}

START = "__start__"
END = "__end__"

Trace = list[tuple[str, dict[str, Any]]]


class AccessViolation(Exception):
    """A node wrote a state channel outside its row of `WRITES`."""


def check_writes(node: str, update: Mapping[str, Any] | None) -> None:
    """Raise `AccessViolation` unless every key in `update` is in the node's row."""
    if node not in WRITES:
        raise AccessViolation(f"unknown node {node}")
    for channel in sorted(update or {}):
        if channel not in WRITES[node]:
            raise AccessViolation(f"{node} may not write {channel}")


Node = Callable[[Any], dict[str, Any] | None]


def guard(node: str, fn: Node) -> Node:
    """Wrap a node so any write outside its `WRITES` row stops the run (plan phase D2).

    Exceptions from the node, including LangGraph's interrupt, pass through untouched.
    """
    if node not in WRITES:
        raise AccessViolation(f"unknown node {node}")

    def guarded(state: Any) -> dict[str, Any] | None:
        update = fn(state)
        check_writes(node, update)
        return update

    guarded.__name__ = getattr(fn, "__name__", node)
    guarded.__doc__ = fn.__doc__
    guarded.__guarded__ = node  # type: ignore[attr-defined]
    return guarded


def _canonical(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode()


def state_digest(values: Mapping[str, Any]) -> str:
    """SHA-256 of a state snapshot in canonical JSON: key order never changes it."""
    return hashlib.sha256(_canonical(dict(values))).hexdigest()


def trace_run(compiled: Any, value: Any, thread_id: str) -> Trace:
    """Run a compiled graph and return its (node, update) steps in order.

    Interrupt markers are dropped: they are a pause, not a write. `value` may be an
    initial state or a `Command(resume=...)` for the operator's move.
    """
    config = {"configurable": {"thread_id": thread_id}}
    trace: Trace = []
    for chunk in compiled.stream(value, config=config, stream_mode="updates"):
        for node, update in chunk.items():
            if node == "__interrupt__":
                continue
            trace.append((node, dict(update or {})))
    return trace


def run_digest(trace: Trace) -> str:
    """One digest for a whole run, so two replays compare in a single assertion."""
    return hashlib.sha256(_canonical(trace)).hexdigest()


def transition_matrix(trace: Iterable[tuple[str, Any]]) -> list[list[int]]:
    """Count node-to-node hand-offs, bracketed by START and END rows and columns."""
    names = [START, *NODES, END]
    index = {name: i for i, name in enumerate(names)}
    matrix = [[0] * len(names) for _ in names]
    previous = START
    for node, _ in trace:
        matrix[index[previous]][index[node]] += 1
        previous = node
    matrix[index[previous]][index[END]] += 1
    return matrix
