---
description: "Use when implementing or modifying event-driven strategy execution, order handling, or backtest engine behavior in backtest/core and backtest/strategies. Covers lifecycle invariants and order semantics."
name: "Engine And Strategy Guidance"
applyTo:
  - "backtest/core/**/*.py"
  - "backtest/strategies/**/*.py"
---

# Engine And Strategy Guidance

- Preserve event-driven lifecycle order: initialize (`on_start`), iterate by bar (`on_bar`), finalize (`on_end`).
- Keep strategy classes focused on signal generation and order creation, not repository internals.
- Treat order status transitions as strict state changes (`PENDING -> FILLED -> CLOSED` or `PENDING -> CANCELLED`).
- Ensure stop-loss and take-profit logic remains directionally correct for both LONG and SHORT paths.
- Do not bypass context repositories when reading accounts, orders, balances, or market data.

# Behavior Safety

- When changing fill logic, verify both market and limit order paths.
- When changing P&L or fee application, ensure gross and net values are still consistent.
- When changing iteration or bar handling, verify timestamp ordering and symbol handling assumptions.
- Add targeted tests for any lifecycle, fill-price, fee, or close-condition change.
