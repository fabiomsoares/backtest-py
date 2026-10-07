# Project Guidelines

## Code Style
- Target Python 3.8+ compatibility unless a task explicitly upgrades version constraints.
- Keep public APIs stable in `backtest/__init__.py` and strategy interfaces.
- Use `Decimal` for monetary or fee-related calculations; avoid float for financial values.
- Keep type hints on public functions and dataclass-like models where possible.
- Follow existing module boundaries instead of moving logic across packages without need.

## Architecture
- Core execution flow lives in `backtest/core/engine.py` and should remain event-driven (`on_start`, `on_bar`, `on_end`).
- Domain models in `backtest/models/` represent trading entities, order lifecycle, balances, and transactions.
- Repository abstractions in `backtest/repositories/` are the source of truth for runtime state.
- Strategies in `backtest/strategies/` should encapsulate decision logic and use context/repositories instead of direct global state.
- API endpoints in `api/routes/` should orchestrate backtest calls but keep business logic in the `backtest/` package.

## Build and Test
- Install dependencies with `pip install -r requirements.txt` or `pip install -e .`.
- Run all tests with `python -m pytest`.
- Run focused tests with `python -m pytest tests/test_core/test_engine.py` (replace file as needed).
- Use `python -m pytest --cov=backtest` for coverage checks when touching core behavior.

## Conventions
- Preserve deterministic tests by controlling random seeds in examples or tests.
- Prefer small, isolated changes and keep unrelated refactors out of feature/fix tasks.
- Update docs in `docs/` or `examples/` when behavior or public usage changes.
- For new trading behavior, add or update tests in `tests/test_core/`, `tests/test_strategies/`, or relevant model/repository suites.
