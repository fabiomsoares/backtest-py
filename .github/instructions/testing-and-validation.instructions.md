---
description: "Use when adding features, fixing bugs, or refactoring code that should be validated with tests in this repository. Includes pytest commands and coverage expectations for backtest behavior changes."
name: "Testing And Validation"
---

# Testing And Validation

- Prefer running targeted pytest files first, then the full suite for cross-module changes.
- Baseline commands:
  - `python -m pytest`
  - `python -m pytest --cov=backtest`
- For core engine changes, prioritize `tests/test_core/`.
- For strategy changes, prioritize `tests/test_strategies/`.
- For model and repository changes, prioritize `tests/test_models/` and `tests/test_repositories/`.

# Test Authoring Guidelines

- Add regression tests for every bug fix that changes logic.
- Use clear arrange-act-assert structure and deterministic input data.
- Validate financially sensitive outputs (fees, P&L, balances, drawdown) with explicit expected values.
- Keep test scope narrow; avoid coupling multiple behaviors in one test unless integration is required.
