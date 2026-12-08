# ADR 0008: The main graph is deterministic, and its memory has an access matrix

- Status: proposed
- Date: 2026-12-08
- Requested by: Sunyata (`metacogna-lab`), in the project thread on 2026-12-08. Awaiting a named decision; nothing in this ADR is accepted until one is recorded here.

## Context

`orchestrator/graph.py` already routes without an LLM: `route_after_intel` is a pure
function of state and `orchestrator/policy.yaml`. Nothing proves it. A replay of the same
event could drift (an injected clock, a dict iteration order, a future LLM node) and no
test would fail. Separately, every node can return any `GraphState` key; nothing stops
`intel` from writing `policy`. The checkpointed state is the graph's memory, and an
unguarded write to it is the same class of fault as memory poisoning in any other system.

## Decision (proposed)

1. **Determinism is a tested property.** Same event + same `policy.yaml` + same injected
   clock gives the same sequence of (node, update) steps and the same state digest,
   before and after an operator resumes an interrupt. Gate: `orchestrator/tests/test_determinism.py`.
2. **The graph's memory has an access matrix.** `orchestrator/determinism.py: WRITES`
   names, per node, the state channels it may write. Widening a row is a trust-boundary
   change and needs an ADR.
3. **No LLM on the main graph's control path.** A language model may later annotate or
   explain (a side channel that no router reads), never route, score or approve.
4. **The operator's move is the only non-deterministic input.** It enters only through
   `Command(resume=...)` at an `interrupt()`, and is replayable from the checkpoint.

## Consequences

- Tests enforce the matrix today; wiring it as a runtime guard in `build_graph` is plan phase D2 in [../../plans/deterministic-graph/README.md](../../plans/deterministic-graph/README.md).
- Future channels for ATT&CK, ATLAS or STIX 2.1 annotations get their own row and column; they never gain a write to `policy`.
- Choice of the durable checkpointer backend stays with `plans/planv1.0/PHASE2.md` P2.2.
- Plan phase D6 adds a watch-only `coherence` channel for the chronotopology detector. Its access row is `{coherence}` only, its inputs come only from the hash-chained ledger, and promoting it out of watch-only needs a new ADR.
- 2026-12-08, Sunyata (decision card): the first deployment, on 2026-12-12, is propose-only with SQLite checkpoints, via `orchestrator/layer.py`. It refuses to start when `policy.yaml: auto_approve_narrow` is on and never calls `enforcerd`. This settles the backend question in `plans/planv1.0/PHASE2.md` P2.2 for that layer only.
- Recorded finding: the ledger clock is inside each proposal's `evidence_digest`, so wall time reaches graph state through the ledger. Replays must inject the recorded clock; this is by design, not drift.
