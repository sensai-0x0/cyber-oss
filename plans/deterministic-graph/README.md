# Deterministic main graph: plan

**Status:** proposed · **Derived from:** [../../spec/DECISIONS/0008-deterministic-main-graph.md](../../spec/DECISIONS/0008-deterministic-main-graph.md), `orchestrator/graph.py`, `orchestrator/determinism.py`, [../../.agents/python-langgraph.md](../../.agents/python-langgraph.md) · **Updated:** 2026-12-08

Universal rules: [../../CLAUDE.md](../../CLAUDE.md). Idioms: [../../.agents/language-idioms.md](../../.agents/language-idioms.md).

## 1. The idea in one paragraph

Thought flowing through the graph is a rank-2 object. Lay the nodes down the rows and the
state channels across the columns: each run fills cells of that matrix, and the
checkpoint is the matrix frozen at a step. Memory then behaves exactly like a defended
network. The columns are assets, the rows are principals, and the set of cells a row may
write is an access-control matrix. A node writing outside its row is lateral movement
inside the agent. Determinism means the second matrix, node-to-node hand-offs, has
one-hot rows for a fixed input, so any deviation in a replay is a signal, not noise.

## 2. The three matrices

| Matrix | Shape | Where | What it tells you |
|---|---|---|---|
| Access `W` | node x channel, boolean | `orchestrator/determinism.py: WRITES` | Who may change which memory. The security boundary of the graph. |
| Write trace `M` | node x channel, counts per run | `trace_run` | What a run actually touched. `M` outside `W` fails a test. |
| Transition `T` | node x node, counts per run | `transition_matrix` | Where control went. One-hot rows on a fixed input; the cluster-intel loop shows as a bounded off-diagonal count. |

Summing `M` over many runs gives the "energy" map the visual artifact draws: which cells
carry the flow. Summing commits and tests per node over time gives the development
energy, the second flow field.

## 3. What deterministic means here

1. No LLM, network or random source on the control path (routers, scoring, approval).
2. Clocks and IDs are injected: `Ledger(clock=...)`, event `observed_at` comes from the producer.
3. Every iteration whose order reaches state is sorted (`cluster_event` sorts indicators).
4. Policy is pinned: `policy.yaml: version` and `policy.yaml: badlist_sha256` are checked on load.
5. Same input gives the same `run_digest`; the resumed state after the same operator move gives the same `state_digest`.

## 4. Checkpoints and the operator's move

The graph pauses at `interrupt()` in `approve_policy` and the operator makes a move with
`Command(resume=...)`. That is the game turn: the board (checkpoint) is frozen, one move
is legal from a closed set, and the next state is a pure function of board and move.

- Today: approve (with TTL) or reject. Durable backend choice stays with `plans/planv1.0/PHASE2.md` P2.2.
- Next: a closed move set `approve | reject | edit_ttl | hold`, validated at the resume boundary (fixes the open `int(ttl_seconds)` error in `.agents/orchestration/obs/state-log.md`).
- Later: what-if replay from any `checkpoint_id` (time travel) to compare two moves without touching the live thread.

## 5. Phases

| Phase | Delivers | Gate |
|---|---|---|
| D0 | `orchestrator/determinism.py` (W, trace, T, digests) + `orchestrator/tests/test_determinism.py`; Claude review in CI | Tests green, ruff clean, outlines strict |
| D1 | Resume validation: closed move set, typed decision, rejection of non-numeric TTL | Adversarial resume tests; I11, I14 unchanged |
| D2 | `W` wired as a runtime guard in `build_graph` (wrap each node; violation stops the run and is logged) | Every existing graph test passes through the guard |
| D3 | Deterministic emitter: seeded synthetic high-traffic `DeltaEvent` stream (lab ranges only) driving many threads, one per defender island | Same seed gives the same set of digests; throughput figure recorded |
| D4 | Annotation side channel `ttp` (planned) for ATT&CK / ATLAS / STIX 2.1 IDs, written only by an `annotate` node no router reads | `W` row for `annotate` is `{ttp}` only |
| D5 | Durable checkpointer wired once P2.2 is decided; what-if replay CLI | Restart tests in `orchestrator/tests/test_checkpointer_restart.py` extended |

## 6. Defence when the tool is used offensively

The same graph that proposes blocks can be pointed at hostile input on purpose. The
controls that keep that safe are the ones above, read as a red team would:

- Hostile `attributes` cannot reach `policy`: only `mitigate`, `propose` and `approval` hold that column, and provenance drops ASSERTED fields before scoring.
- A forged resume payload is the only free input; D1 closes it.
- The emitter (D3) never leaves lab ranges; active probing still needs a signed scope bundle.
- Python is routing only (I7). `enforcerd` remains the enforcement point.

## 7. Deferred, with seams left

MITRE ATT&CK, MITRE ATLAS and STIX 2.1 are not in this plan's build. D4 reserves the
channel and the access row so they can be added without touching routing.
