# Language idioms (index)

**Status:** authoritative · **Derived from:** [go.md](go.md), [python-langgraph.md](python-langgraph.md), [orchestration/language-idioms.md](orchestration/language-idioms.md) · **Updated:** 2026-12-08

Universal rules: [../CLAUDE.md](../CLAUDE.md). These are rules, not suggestions. Reviewers
reject code that breaks them. The full rule text lives in the files below; this file is
the single entry point CLAUDE.md names, so it holds no rule of its own that could drift.

| Language | Rule file | Core style guides it enforces |
|---|---|---|
| Go | [go.md](go.md), [orchestration/language-idioms.md](orchestration/language-idioms.md#go) | Effective Go, Go Code Review Comments, Uber Go Style Guide |
| Python / LangGraph | [python-langgraph.md](python-langgraph.md), [orchestration/language-idioms.md](orchestration/language-idioms.md#python) | PEP 8, PEP 257, PEP 484 and the typing docs |

Gates: `gofmt`, `go vet`, `go test -race` for Go; `ruff check`, `ruff format`, `pytest` for Python.
