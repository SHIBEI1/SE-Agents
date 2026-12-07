# Contracts (draft 0.1)

This directory contains the versioned handoff contracts for the three course
assignments:

- `design_spec.schema.json` — homework 1 output / homework 2 input.
- `orchestration_handoff.schema.json` — homework 2 output manifest / homework 3 input.

The human-readable contract, examples and open questions are in
`docs/接口契约-作业1到作业3-v0.1-draft.md`.

Implementation:

- `src/orchestrator/contracts.py` — validation, Markdown adapter, plan mapping,
  handoff package exporter.
- `python -m orchestrator import-spec <input> --output spec.json`
- `python -m orchestrator --plan <plan> --db <db> export-handoff --spec spec.json --out handoff/`

Version rules: additive optional fields are minor changes; removing or changing
required fields is a major change. Unknown future fields belong under
`extensions` so older readers can ignore them.
