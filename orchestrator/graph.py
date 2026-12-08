"""Cluster -> Intel -> Mitigate StateGraph with bounded cyclic refinement."""

import sqlite3
from collections.abc import Callable, Sequence
from datetime import datetime
from pathlib import Path

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph

from orchestrator.cluster import cluster_event
from orchestrator.determinism import guard
from orchestrator.ledger import (
    Challenger,
    Ledger,
    LedgerWriter,
    make_propose_node,
    make_record_node,
)
from orchestrator.policy import approve_policy, synthesize_policy
from orchestrator.score import route_after_intel, score_threat_intel
from orchestrator.state import GraphState


def build_graph(
    checkpointer=None,
    ledger: LedgerWriter | None = None,
    challengers: Sequence[Challenger] = (),
):
    """Compile the graph; supply a durable checkpointer outside tests.

    A ledger, when given, gets one appended record per completed run. It is write-only:
    the graph never reads it, and a failed write leaves the decision unchanged.
    Challengers are shadow scorers: they run after the decision, only when a ledger is given,
    and their output goes into the ledger record and nowhere else.
    Every node runs inside `guard`, so a write outside its access-matrix row stops the run
    (ADR 0008).
    """
    builder = StateGraph(GraphState)
    builder.add_node("cluster", guard("cluster", cluster_event))
    builder.add_node("intel", guard("intel", score_threat_intel))
    builder.add_node("mitigate", guard("mitigate", synthesize_policy))
    builder.add_node("approval", guard("approval", approve_policy))
    builder.add_edge(START, "cluster")
    builder.add_edge("cluster", "intel")
    builder.add_conditional_edges(
        "intel", route_after_intel, {"cluster": "cluster", "mitigate": "mitigate"}
    )
    if ledger is None:
        builder.add_edge("mitigate", "approval")
        builder.add_edge("approval", END)
    else:
        # The proposal is recorded before review so the operator can cite it (ADR 0005).
        builder.add_node("propose", guard("propose", make_propose_node(ledger)))
        builder.add_edge("mitigate", "propose")
        builder.add_edge("propose", "approval")
        builder.add_node("record", guard("record", make_record_node(ledger, challengers)))
        builder.add_edge("approval", "record")
        builder.add_edge("record", END)
    return builder.compile(checkpointer=checkpointer)


def build_sqlite_checkpointer(db_path: str) -> SqliteSaver:
    """Return a durable, file-backed checkpointer option for `build_graph`.

    This is an opt-in alternative to the in-memory `MemorySaver` used in
    tests and by callers that don't need restart-safe interrupts; it is
    NOT wired in as `build_graph`'s default. Choosing SQLite (vs. Postgres
    or another backend) for production is a pending human checkpoint
    (see plans/planv1.0/PHASE2.md P2.2) and must not be inferred as
    approved from the mere existence of this helper.

    A fresh `SqliteSaver` built from the same `db_path` (e.g. after a
    process restart) will resume from any checkpoints already persisted
    to that file, including a pending `interrupt()`.
    """
    connection = sqlite3.connect(db_path, check_same_thread=False)
    return SqliteSaver(connection)


def build_durable_graph(
    checkpoint_path: str | Path,
    ledger_path: str | Path,
    clock: Callable[[], datetime] | None = None,
):
    """Compile the graph with SQLite checkpoints and a file-backed ledger.

    The ledger is constructed here so `graph.py` stays the only module that imports it
    (`test_no_graph_node_reads_the_ledger`). `clock` stamps ledger records.
    """
    return build_graph(
        checkpointer=build_sqlite_checkpointer(str(checkpoint_path)),
        ledger=Ledger(ledger_path, clock=clock),
    )
