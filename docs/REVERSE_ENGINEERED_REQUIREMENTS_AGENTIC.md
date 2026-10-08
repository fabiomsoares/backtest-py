# Reverse-Engineered Requirements (Agentic Development Ready)

## 1. Purpose

This document captures reverse-engineered requirements from the current codebase implementation and tests.

It is intended to:

1. Provide a reliable baseline for rewriting official requirements.
2. Distinguish implemented behavior from planned behavior.
3. Enable agentic development with explicit contracts, acceptance criteria, and traceability.

## 2. Scope Status

### 2.1 Current (Implemented)

1. Library-first backtesting workflow via `BacktestEngine` and `BaseStrategy`.
2. Event-driven strategy lifecycle (`on_start`, `on_bar`, `on_end`).
3. In-memory repository architecture for entities, orders, balances, and transactions.
4. Core domain validation across models (orders, balances, market data, trading rules).
5. Basic execution and metrics output from engine run.
6. Unit test coverage for core behavior and key model/repository rules.

### 2.2 Planned or Partial

1. API routes exist as placeholders but are not implemented.
2. CLI command modules exist as placeholders but are not implemented.
3. Advanced order/risk behavior in docs (slippage, richer service layer) is partially represented and not fully wired into engine flow.

## 3. System Intent

The project is a production-oriented backtesting framework that prioritizes:

1. Event-driven strategy execution.
2. Financial precision with `Decimal` in domain and execution logic.
3. Explicit order lifecycle and fee tracking.
4. Repository-based separation of runtime state and static configuration.

## 4. Functional Requirements

### 4.1 Data and Input Contract

FR-01 The engine must accept a pandas DataFrame indexed by datetime, or convert index to datetime if possible.

FR-02 The input data must include at least a `close` column; missing required columns must raise an error.

FR-03 Optional OHLCV fields (`open`, `high`, `low`, `volume`) should be supported, with fallback to `close` when missing for bar construction.

FR-04 The engine must support optional `start_date` and `end_date` filters.

### 4.2 Execution Lifecycle

FR-05 Before each run, runtime state must be reset while static configuration remains intact.

FR-06 The strategy lifecycle must execute in this order: `on_start` once, `on_bar` for each bar, `on_end` once.

FR-07 For each bar, the engine must process strategy orders, update open-order state, evaluate exits, and snapshot account balance.

FR-08 At run completion, all remaining open positions must be closed using the latest bar context.

### 4.3 Order Execution and Position Behavior

FR-09 Orders returned by strategies must be instances of `TradingOrder` compatible with repository persistence.

FR-10 Long orders must open positions and reduce current cash balance by notional plus fill fee.

FR-11 Short orders in current engine behavior must act as close signals against open long positions for matching symbol context.

FR-12 Stop-loss and take-profit levels on open positions must be evaluated on each bar.

FR-13 Position closure must transition order status and compute gross/net PnL using order lifecycle methods.

### 4.4 Metrics and Outputs

FR-14 The engine run result must include at minimum: `initial_capital`, `final_balance`, `total_return`, `total_pnl`, `num_trades`, `num_open_positions`.

FR-15 Win/loss metrics should be returned when closed trades exist.

FR-16 Balance history must be retrievable as a timestamp-indexed DataFrame.

FR-17 Orders must be retrievable after run completion.

### 4.5 Strategy Authoring Contract

FR-18 All concrete strategies must implement `on_bar`.

FR-19 Strategy helper methods must support market-order creation and account-balance access through context repositories.

FR-20 Built-in strategy behavior (moving average and momentum) must preserve current signal semantics unless a requirement explicitly changes them.

### 4.6 Repository Contracts

FR-21 Repositories must support CRUD over UUID-based identity.

FR-22 Specialized repositories must provide domain query methods (by ticker/code/pair/account/agent/status/run/time range).

FR-23 Runtime and configuration data separation in `BacktestContext` must remain explicit and reset-safe.

FR-24 Market data repository must preserve chronological retrieval semantics for symbol/timeframe keys.

### 4.7 Domain Model Integrity

FR-25 Models must reject invalid states at construction and lifecycle transitions.

FR-26 `TradingOrder` must enforce valid status transitions: `PENDING -> FILLED -> CLOSED` and `PENDING -> CANCELLED`.

FR-27 `TradingRules` must validate leverage configuration, directional permission, and constraints (min volume/notional/margin).

FR-28 `BarData` must validate OHLC relationship correctness and non-negative volume.

FR-29 Account and balance models must enforce non-negative balance invariants where defined.

## 5. Non-Functional Requirements

NFR-01 Financial precision must use `Decimal` in domain/execution-sensitive paths.

NFR-02 Public run outputs should remain serialization-friendly (current implementation emits float-oriented metric fields).

NFR-03 The package should remain compatible with Python 3.8+ unless version policy is explicitly revised.

NFR-04 Execution and tests should be deterministic for seeded synthetic datasets.

NFR-05 Model/repository design should preserve auditability and traceability of state changes.

NFR-06 Validation must fail fast with explicit exceptions for invalid inputs/states.

## 6. Out-of-Scope (Current)

1. Fully implemented REST API behavior.
2. Fully implemented CLI command behavior.
3. Durable storage persistence beyond in-memory repositories.
4. Full slippage and advanced execution microstructure simulation.

## 7. Test-Implied Acceptance Criteria

AC-01 Engine initialization must succeed with explicit context and also without context using default setup paths.

AC-02 Engine run must return required metric keys and non-empty balance history for valid datasets.

AC-03 Engine run with invalid/empty required data must raise `ValueError`.

AC-04 `close`-only datasets must be accepted and executable.

AC-05 Strategy lifecycle hooks must be callable and stateful behavior must be preserved.

AC-06 Order creation helpers must produce valid `TradingOrder` objects and preserve stop-loss/take-profit fields.

AC-07 Balance and transaction models flagged as immutable must reject mutation.

AC-08 Transaction and balance repositories must return time-sorted records and support run scoping/clearing.

## 8. Module Requirement Map

### 8.1 Core Engine

Files:

1. `backtest/core/engine.py`

Responsibilities:

1. Data preparation and validation.
2. Event loop and lifecycle orchestration.
3. Order execution, exits, forced closures.
4. Balance snapshots and metric aggregation.

### 8.2 Strategies

Files:

1. `backtest/strategies/base.py`
2. `backtest/strategies/moving_average.py`
3. `backtest/strategies/momentum.py`

Responsibilities:

1. Signal generation on each bar.
2. Context-based account/order access.
3. Lifecycle-safe internal state management.

### 8.3 Models

Files:

1. `backtest/models/orders.py`
2. `backtest/models/spot_order.py`
3. `backtest/models/trading_rules.py`
4. `backtest/models/market_data.py`
5. `backtest/models/financial_entities.py`
6. `backtest/models/backtest_run.py`
7. `backtest/models/balance.py`
8. `backtest/models/transaction.py`

Responsibilities:

1. Represent validated domain state.
2. Enforce lifecycle and invariant rules.
3. Support fee, leverage, and PnL semantics.

### 8.4 Repositories

Files:

1. `backtest/repositories/base.py`
2. `backtest/repositories/context.py`
3. `backtest/repositories/entity_repositories.py`
4. `backtest/repositories/order_repositories.py`
5. `backtest/repositories/balance_repository.py`
6. `backtest/repositories/transaction_repository.py`
7. `backtest/repositories/market_data_repository.py`
8. `backtest/repositories/setup_helpers.py`

Responsibilities:

1. Entity storage and retrieval contracts.
2. Runtime-state reset boundaries.
3. Domain query patterns for engine and strategy workflows.

### 8.5 Metrics

Files:

1. `backtest/metrics/performance.py`
2. `backtest/metrics/returns.py`
3. `backtest/metrics/risk.py`

Responsibilities:

1. Compute returns and risk metrics from time series.
2. Provide summary metrics for reporting.

### 8.6 External Interfaces (Planned)

Files:

1. `api/routes/backtest.py`
2. `api/routes/strategies.py`
3. `api/models/schemas.py`
4. `cli/main.py`
5. `cli/commands/run.py`

Responsibilities:

1. Define future service/CLI interfaces.
2. Do not represent completed behavior yet.

## 9. Agentic Development Operating Model

### 9.1 Work Unit Types

1. Engine behavior change.
2. Strategy behavior change.
3. Domain model invariant change.
4. Repository query/contract change.
5. Metrics/reporting change.
6. API or CLI implementation work.

### 9.2 Task Template (Per Agentic Change)

Each change request should include:

1. Requirement IDs affected (example: FR-07, FR-12, NFR-01).
2. Target modules/files.
3. Behavioral delta (before vs after).
4. Risk classification (low, medium, high).
5. Required tests to add/update.
6. Verification commands.

### 9.3 Definition of Done

A change is done when:

1. Requirements mapping is explicit and complete.
2. Code and tests are updated consistently.
3. No regressions in impacted suites.
4. Output contracts remain backward compatible unless versioned change is declared.
5. Documentation is updated for any externally visible behavior change.

### 9.4 Guardrails

1. Do not change strategy lifecycle order without explicit requirement revision.
2. Do not replace `Decimal` with float in financial logic.
3. Do not bypass repository/context boundaries with global mutable state.
4. Do not alter order state transition semantics without test updates.
5. Treat API/CLI TODO modules as planned scope unless explicitly implementing them.

## 10. Traceability Matrix (Starter)

| Requirement | Primary Code Anchor | Primary Test Anchor |
|---|---|---|
| FR-01 to FR-04 | `backtest/core/engine.py` | `tests/test_core/test_engine.py` |
| FR-05 to FR-08 | `backtest/core/engine.py`, `backtest/repositories/context.py` | `tests/test_core/test_engine.py` |
| FR-09 to FR-13 | `backtest/models/orders.py`, `backtest/core/engine.py` | `tests/test_strategies/test_base.py` |
| FR-14 to FR-17 | `backtest/core/engine.py`, `backtest/metrics/performance.py` | `tests/test_core/test_engine.py`, `tests/test_metrics/test_returns.py` |
| FR-18 to FR-20 | `backtest/strategies/base.py`, `backtest/strategies/*` | `tests/test_strategies/test_base.py` |
| FR-21 to FR-24 | `backtest/repositories/*` | `tests/test_repositories/*` |
| FR-25 to FR-29 | `backtest/models/*` | `tests/test_models/*` |

## 11. Rewrite Guidance

When converting this into official requirements docs:

1. Keep each requirement tagged as `Current`, `Planned`, or `Deferred`.
2. Keep requirement IDs stable for change tracking.
3. Split product requirements from implementation notes.
4. Keep acceptance criteria testable and objective.
5. Keep roadmap items separate from currently enforced behavior.
