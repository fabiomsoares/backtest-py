---
description: "Use when editing Python code in this repository, including models, repositories, engine logic, CLI, API routes, and examples. Covers typing, financial precision, and safe refactoring expectations."
name: "Python Quality Rules"
applyTo: "**/*.py"
---

# Python Quality Rules

- Keep financial math in `Decimal` end-to-end (inputs, intermediate values, outputs).
- Avoid implicit behavior changes in engine loops, order lifecycle transitions, or repository persistence semantics.
- Preserve existing naming and structure patterns in each package (`core`, `models`, `repositories`, `strategies`, `metrics`, `api`, `cli`).
- Add concise docstrings for new public classes and public methods.
- Prefer explicit validation and clear error messages over silent fallbacks.
- Avoid introducing new heavyweight dependencies unless required by the task.

# Safe Change Checklist

- If changing signatures, update call sites and relevant tests in the same change.
- If changing model fields or semantics, verify tests under `tests/test_models/` and `tests/test_repositories/`.
- If touching strategy behavior, verify tests and examples that rely on event-driven hooks.
- Keep imports sorted and remove dead code introduced during edits.
