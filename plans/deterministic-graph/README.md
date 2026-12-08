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
- D1 (built): a closed move set, `{"approved": false}` or `{"approved": true}` with an optional positive integer `ttl_seconds`, parsed by `orchestrator/policy.py: parse_move`. Anything else fails closed to `observe`. Holding is simply not resuming.
- Later: what-if replay from any `checkpoint_id` (time travel) to compare two moves without touching the live thread.

## 5. Phases

| Phase | Delivers | Gate |
|---|---|---|
| D0 | `orchestrator/determinism.py` (W, trace, T, digests) + `orchestrator/tests/test_determinism.py`; Claude review in CI | Tests green, ruff clean, outlines strict |
| D1 | Resume validation: closed move set, typed decision, fail closed (built, `orchestrator/tests/test_operator_move.py`) | Adversarial resume tests; I11, I14 unchanged |
| D2 | `W` wired as a runtime guard in `build_graph` via `determinism.guard` (built) | Every existing graph test passes through the guard |
| D3 | Deterministic emitter: seeded synthetic high-traffic `DeltaEvent` stream (lab ranges only) driving many threads, one per defender island | Same seed gives the same set of digests; throughput figure recorded |
| D4 | Annotation side channel `ttp` (planned) for ATT&CK / ATLAS / STIX 2.1 IDs, written only by an `annotate` node no router reads | `W` row for `annotate` is `{ttp}` only |
| D5 | Durable checkpointer wired once P2.2 is decided; what-if replay CLI | Restart tests in `orchestrator/tests/test_checkpointer_restart.py` extended |
| D6 | Emergent Cyber Chronotopology (watch-only) and cryptographic defence, section 8 | Gates G1 to G7 in section 8 |

## 6. Defence when the tool is used offensively

The same graph that proposes blocks can be pointed at hostile input on purpose. The
controls that keep that safe are the ones above, read as a red team would:

- Hostile `attributes` cannot reach `policy`: only `mitigate`, `propose` and `approval` hold that column, and provenance drops ASSERTED fields before scoring.
- A forged resume payload is the only free input; D1 closes it. Before D1, `{"approved": "false"}` approved a broad action because `bool("false")` is true.
- The emitter (D3) never leaves lab ranges; active probing still needs a signed scope bundle.
- Python is routing only (I7). `enforcerd` remains the enforcement point.

## 7. Deferred, with seams left

MITRE ATT&CK, MITRE ATLAS and STIX 2.1 are not in this plan's build. D4 reserves the
channel and the access row so they can be added without touching routing.

## 8. D6: Emergent Cyber Chronotopology (watch-only) and cryptographic defence

**Hypothesis.** Adversarial behaviour can show discoverable spatiotemporal coherence even
when each event looks benign. An incident is a candidate structure found by temporal
coherence + relational convergence + behavioural evidence, not a predefined object.

**Object.** The interaction tensor `X[i, j, r, t]`: participants `i`, `j`, interaction
type `r`, time window `t`. The matrices in section 2 are projections of it: collapse
participants to graph nodes and drop `t` for `T`; sum over `t` for the energy map.
Spatial, temporal, spectral, topological and causal views are further projections of
the same data.

**Placement.** A shadow scorer beside the graph, shaped like `orchestrator/campaign.py`:
`orchestrator/chronotopology.py` (planned, this plan). It writes only a `coherence`
channel (planned, ADR 0008) and no router, scorer or approval reads it.

**Cryptographic defence.** A detector that finds structure in history is only as
trustworthy as the history, so every input and output is tamper-evident:

- Windows are built only from records in the hash-chained ledger (`orchestrator/ledger.py`); a window carries the first and last `record_hash` it covers, and a broken chain refuses the window.
- Each finding carries `state_digest` of its window and the detector version, and is appended to the ledger like a challenger score, so a replay can prove it saw the same bytes.
- Checkpoints are chained: each checkpoint's `state_digest` is recorded with its parent's, so an edited checkpoint (memory poisoning) is detected on resume.
- The detector holds no key. Only `operator/` signs actions (Ed25519); hunter commands stay signed per ADR 0007. A finding can never become a signed action without a named operator decision.
- Synthetic campaigns in the D3 emitter include a tampering case (a reordered, dropped and forged record) that must be refused.

**Gates (all hard).**

| Gate | Check |
|---|---|
| G1 Watch-only | `WRITES` row for the detector is `{coherence}`; a test proves policy and routing are byte-identical with the detector on and off |
| G2 Replay evidence | Lead time and false-flag rate measured with `orchestrator/eval/replay.py` on recorded campaign timelines, not only planted paths |
| G3 Null baseline | Each finding beats a shuffled-time and a background-only control; reported with a correction for the number of entities, frequencies and windows searched |
| G4 Jitter robustness | Planted campaigns with randomised cadence are still found through relational and behavioural evidence, or the miss is reported |
| G5 Cost bound | Topological and spectral passes run on windowed summaries; throughput at the D3 emitter rate is recorded, and a window that overruns is skipped and logged, never truncated silently |
| G6 Tamper evidence | Reordered, dropped, forged and checkpoint-edited inputs are all refused, with the failing hash named |
| G7 Determinism | Same seed and ledger give the same findings and digests (section 3) |

Promotion out of watch-only is a separate ADR, and waits on the SHR-007 fix recorded in `plans/ml-add/` so a better detector cannot raise auto-approved blocks.

## 9. Saturday 2026-12-12: propose-only protective layer

What can go live safely this week is the deterministic graph in **propose-only** mode:
events are triaged, scored, recorded in the ledger, and every mitigation pauses for the
operator's move. Nothing is applied automatically (`policy.yaml: auto_approve_narrow`
stays false) and `enforcerd` is not in the loop.

Decided 2026-12-08 by Sunyata: propose-only with SQLite checkpoints. Entry point
`orchestrator/layer.py` (`build_protective_layer`, `submit`, `resume`): one thread per
event, refuses to start if auto-approval is on, tested across a simulated restart in
`orchestrator/tests/test_layer.py`.

Ready: D0 (determinism tests), D1 (closed move set), D2 (runtime access guard), the
hash-chained ledger, the SQLite checkpointer with restart tests.

Not ready, so enforcement waits: rate limiter (I6), durable mitigation and reaper
(I12, I13), scope bundle wired into `hunterd serve`, scope key custody (HC-2). The
durable checkpointer backend is a human decision (`plans/planv1.0/PHASE2.md` P2.2).
