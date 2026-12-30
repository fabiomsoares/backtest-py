# backtest-py

[![Python Version](https://img.shields.io/badge/python-3.8%2B-blue)](https://www.python.org/downloads/)
[![License](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

A production-grade backtesting framework in Python for testing trading strategies on historical data with realistic order execution, fee tracking, and comprehensive performance metrics.

## Features

- 🚀 **Event-Driven Architecture**: Modern on_bar() pattern supporting real-time trading workflows
- 💰 **Production-Grade Models**: Decimal precision, realistic fees, leverage support, and P&L tracking
- 📊 **Comprehensive Metrics**: Total return, win rate, max drawdown, and more
- 📈 **Built-in Strategies**: Moving average crossover, momentum, RSI, and more
- 🔧 **Extensible**: Easy to create custom event-driven strategies
- 📦 **Well-Structured**: Clean repository pattern with BacktestContext
- 🧪 **Tested**: Comprehensive test suite with validation
- 📚 **Documented**: Extensive documentation and working examples

## Quick Start

### Installation

```bash
# Install from source
git clone https://github.com/fabiomsoares/backtest-py.git
cd backtest-py
pip install -e .
```

### Basic Usage

```python
from backtest import (
    BacktestEngine,
    BacktestContext,
    setup_example_configuration,
)
from backtest.strategies import MovingAverageStrategy
from decimal import Decimal
import pandas as pd

# Load your historical data (DataFrame with 'close' column and datetime index)
# data = pd.read_csv('your_data.csv', index_col='date', parse_dates=True)

# Setup BacktestContext (manages brokers, accounts, orders, etc.)
context = BacktestContext()
setup_example_configuration(context)

# Create an event-driven strategy
strategy = MovingAverageStrategy(fast_window=20, slow_window=50)

# Initialize the backtest engine
engine = BacktestEngine(
    strategy=strategy,
    context=context,
    initial_capital=Decimal("100000"),
)

# Run backtest
results = engine.run(data, symbol="AAPL")

# Display results
print(f"Total Return: {results['total_return']:.2f}%")
print(f"Number of Trades: {results['num_trades']}")
if 'win_rate' in results:
    print(f"Win Rate: {results['win_rate']:.2f}%")
if 'max_drawdown' in results:
    print(f"Max Drawdown: {results['max_drawdown']:.2f}%")
```

## Project Structure

```
backtest-py/
├── backtest/                 # Main package
│   ├── core/                 # Core backtesting engine
│   │   └── engine.py         # Main backtest engine with event-driven execution
│   ├── models/               # Production-grade domain models
│   │   ├── orders.py         # TradingOrder with fees, leverage, P&L tracking
│   │   ├── financial_entities.py  # Account, Broker, Asset, TradingPair
│   │   ├── market_data.py    # BarData, TimeFrame for OHLCV data
│   │   ├── trading_rules.py  # Fee schedules and trading rules
│   │   └── backtest_run.py   # BacktestRun, AccountBalance, AccountTransaction
│   ├── repositories/         # Repository pattern for state management
│   │   ├── context.py        # BacktestContext - central repository manager
│   │   ├── order_repositories.py   # Order and order history repositories
│   │   ├── entity_repositories.py  # Asset, broker, account repositories
│   │   └── setup_helpers.py  # Configuration helpers (Binance, XP, etc.)
│   ├── strategies/           # Event-driven trading strategies
│   │   ├── base.py           # BaseStrategy with on_bar() lifecycle
│   │   ├── moving_average.py # MA crossover strategy
│   │   └── momentum.py       # Momentum strategy
│   ├── metrics/              # Performance metrics
│   │   └── performance.py    # Comprehensive performance calculations
│   └── utils/                # Utility functions
│       └── helpers.py        # Helper functions
├── tests/                    # Test suite
├── examples/                 # Working examples
│   ├── analysis/             # Forecasting and statistical analysis notebooks
│   ├── basic_backtest.py     # Simple MA strategy example
│   ├── custom_strategy.py    # Custom RSI strategy example
│   └── new_models_demo.py    # Production features demo
├── docs/                     # Documentation
│   ├── NEW_MODELS.md         # Production models overview
│   ├── trading_rules_guide.md # Fee and trading rules guide
│   └── order_execution.md    # Order lifecycle documentation
└── scripts/                  # Utility scripts
```

The [unconditional distribution forecast](examples/analysis/distribution_forecast.ipynb)
notebook downloads M1 history, estimates next-candle high, low, and close
distributions, and evaluates them with walk-forward forecasts.
The [channel profile](examples/analysis/channel_profile.ipynb) notebook profiles
the price levels of the last M completed WIN M5 candles beside the candlestick
chart: histograms of highs/lows and opens/closes, and stacked low–high
rectangles whose areas equal the candle volumes. Its clickable explorers require Google Colab;
the static charts run in any notebook.

The [conditional distribution forecast](examples/analysis/conditional_distribution_forecast.ipynb)
notebook loads completed M5 or M15 candles and explores nearest historical
contexts and their subsequent outcomes in Google Colab, with a forecast
histogram, a 95% high/low zone, and a check of its past coverage. It also lists
likely missing data and skips windows that cross confirmed holes.

The [oracle trade labels](examples/analysis/oracle_trade_labels.ipynb) notebook
uses hindsight to find the best netting day trades at candle opens, net of
spread and slippage and above a minimum profit per trade. It saves one row per
decision (`buy`, `sell` or `none`) for exploratory analysis and draws the orders
on a navigable chart. It then searches for the past contexts most similar to
the last M completed candles (relative OHLC and log volume) and shows whether
the oracle bought, sold, flipped or stayed flat there. It then backtests that
buy-versus-sell vote with `SimulationEngine` on the second half of the history,
with a stop loss and take profit, and reports wealth, drawdown, Sharpe and
recovery factor. A last section trains neural networks (PyTorch) to predict the
oracle's buys and sells and optimizes the exits with a genetic algorithm on a
validation slice of the first half. The labels use future prices: use them only
as targets.

## Multi-Algorithm Simulation Engine

`SimulationEngine` supports multiple broker accounts, trading pairs, and
algorithm bindings. A `SimulationContext` provides the baseline data and
configuration; a `SimulationRun` selects one algorithm setup.

`Algorithm.on_start` receives an `AlgorithmStartState` with configuration and
initial balance, but no market bars. Implementations that previously accessed
`current_bar` or `history` in `on_start` must move that logic to `on_bar`.

**Timing limitation:** this engine does not yet implement the requested
next-bar-open execution or a complete multi-timeframe causal clock. Market
actions currently execute at the current bar's close, and bar timestamps denote
the start of the bar. Do not treat its results as proof of absence of
look-ahead bias.

### Local setup workspace

Install the optional API dependencies, then set a password and run the local
workspace. The following password prompt is for Bash; enter at least 12
characters. Do not put the password in the command line or source code.

```bash
python -m pip install -e '.[api]'
read -rs -p 'Workspace password: ' BACKTEST_APP_PASSWORD; echo
export BACKTEST_APP_PASSWORD
python -m uvicorn api.app:app --host 127.0.0.1 --port 8000
unset BACKTEST_APP_PASSWORD
```

Open `http://127.0.0.1:8000` to sign in. To run a backtest:

1. Save complete linear contract and tax rules for the exact broker and pair.
2. Save a **One-bar momentum** setup with an HTTPS Parquet URL or upload, its
   bar duration, inclusive local dates, timezone and starting balance.
3. Open **View or edit algorithm** to edit the setup's restricted Python-like
   source and save a new version. Select **Run backtest**, watch **Workspace
   runs**, then load the result to inspect the wealth chart, trades, orders and
   position marks.

The workspace uses `data/local_app.sqlite3` by default; `BACKTEST_APP_DB`
overrides it. Runs, exact setup/source and rule snapshots, order and position
histories, trades, tax events, balances and source hashes are persisted in the
run record. Downloaded source files are not retained; preserve the input
yourself if it might change. Existing legacy results
remain browsable from `data/backtest_results.sqlite3`, or `BACKTEST_RESULTS_DB`.
They were generated by the legacy engine and should not be assumed causal.
Only one workspace instance may use a database at a time. A single worker
processes at most four queued/running jobs; a server restart marks unfinished
jobs as interrupted rather than resuming them.

Inputs must be Parquet files with unique OHLCV and timestamp columns, aware
timestamps and chronological non-overlapping bars. The bar timestamp is its
start; the provided duration must match the source. Uploads and downloads are
limited to 100 MiB, 300,000 rows and 256 MiB of uncompressed Parquet data.
Backtest periods are limited to 18,300 days. HTTPS downloads reject private or
non-public addresses and revalidate redirects; URLs are stored in plaintext,
so do not put credentials in them. Uploaded files are stored beside the
workspace database. New databases and uploads use private POSIX permissions;
existing files keep their current permissions.

### WIN$N M5-to-M15 smoke test

The public [WIN$N M5 consolidated Parquet file](https://www.fabiosoares.com/iamt5/WIN%24NM5_Consolidated_Enhanced.parquet)
was verified with `DateTime_UTC` (UTC-aware timestamps) and OHLCV columns. It
contains 272,211 chronologically ordered rows from 2015-05-12 through
2026-12-04, so it fits the workspace's bounded input limits. To exercise the
real web runner with the one-bar momentum algorithm:

1. Save XP trading rules for `WIN$N` with tick size `5`, tick value `1` BRL,
   margin `155` BRL per contract, and round-trip fee `0.50` BRL. Complete the
   tax settings as in the existing rule draft.
2. Save a setup with pair `WIN$N`, algorithm **One-bar momentum**, data URL
   `https://www.fabiosoares.com/iamt5/WIN$NM5_Consolidated_Enhanced.parquet`,
   timestamp column `DateTime_UTC`, market bar duration `5` minutes, strategy
   working timeframe `15` minutes, timezone `America/Sao_Paulo`, and dates
   `2026-12-01` through `2026-12-04`.
3. Run it from **Workspace runs** and load the result to inspect the wealth
   chart, orders, position history, trades, and payoff.

Restart any workspace process that predates `working_timeframe_minutes` before
creating this setup; older running servers reject that field.

[`examples/win_m5_m15_smoke_colab.ipynb`](examples/win_m5_m15_smoke_colab.ipynb)
repeats this case in Colab. It installs the `development-refactor` branch from
GitHub by default; change `GIT_REF` to a published branch, tag, or commit as
needed. Push the changes to that ref first—Colab cannot access local,
uncommitted edits. The notebook uses the same validated Parquet loader and
causal runner as the web workspace. It also runs scripted netting and hedging
lifecycle examples on twelve historical M5 bars, with a separate gross P&L
calculation. Those examples select actions using the chosen window and are
fixtures, not predictive strategies or external validation.

#### Optional MT5 reference

The notebook can compare its **original netting M15 momentum baseline** with
independently generated MT5 results. The enhanced lifecycle and hedging cases
are not covered by this MT5 reference. Compile
[`examples/mt5_win_momentum_reference.mq5`](examples/mt5_win_momentum_reference.mq5)
in MetaEditor, then run it in the MT5 Strategy Tester on the matching WIN
symbol, M5 timeframe, a netting account, and the intended generated-tick mode.
Set the EA's `RangeStart` and exclusive `RangeEnd` to the notebook period in
**broker-server time**. Run the tester beyond the range until the first tick
after `RangeEnd`, including across weekends if necessary. Check the Experts
log for `error=false` and `reached range end=true`. The EA writes
`backtest_m5_bars.csv` and `backtest_deals.csv` to the MT5 Common Files
directory shown in the log. It is restricted to the tester, not live trading.

Upload both files to Colab, set their paths and the verified server UTC offset
in the last notebook cell, and execute it. The comparison requires the
unmodified one-bar-momentum source, netting, M15 signals and volume 1. It checks
full M5 bar coverage and OHLC, ordered market fills, prices, volumes, timestamps
and gross realized P&L; MT5 commission and swap are reported separately.
An empty or missing deal export is not a successful validation. A mismatch
must be investigated, not automatically treated as an engine defect: MT5 may
use different chart prices, bid/ask spread, execution rules, or generated
intrabar ticks. MT5's
[tick-generation documentation](https://www.mql5.com/en/book/automation/tester/tester_ticks)
explains its modes. Run both systems on the same history and verify the
effective server offset throughout the period; the comparison currently
accepts one fixed offset. The MQL5 reference requires an MT5 tester run and
has not been compiled or executed by this Python test suite.

The workspace uses a restricted Python-like DSL interpreted without `exec`.
Its entry point is `def on_bar(bar, state):`; unsupported Python syntax is
rejected. For M1 source data, the runner processes each completed minute and
can call the strategy on a configured larger working timeframe. References to
other minute timeframes are built incrementally from completed source bars;
incomplete aggregates are exposed as partial bars and are not treated as
completed bars. Timeframe buckets currently align to UTC.

Choose `NETTING` (the default) or `HEDGING` in the setup. Netting keeps one
position per account, broker and pair: same-direction fills increase its
volume at the weighted-average entry; opposing fills close the existing
exposure and open any excess in the other direction. Incoming protection
replaces the old stop and take on an increase, including clearing omitted
levels. An already-crossed level closes at the current execution price.
When calling `run_momentum` directly, pass
`position_mode=PositionMode.HEDGING` to select hedging.

Hedging keeps fills separate. In either engine, an algorithm may split a
hedged position with `splitPosition(positionId=..., size=...)`, or merge
two with `mergePositions(positionId=..., otherPositionId=...)`. Splits
inherit entry and protection. Same-direction merges use a weighted entry and
the second position's protection; opposite-direction merges close the matched
quantities of both positions at the current price, charging normal closing
fees and realizing P&L and tax. Any remaining position keeps its protection.
Splits and merges require distinct, valid positions for the same account,
broker and pair; both split quantities must be positive.

The workspace DSL supports market and limit `createPosition`, partial or full
`closePosition`, `modifyPosition`, and partial or full `cancelOrder` for
resting limits. A cancellation size of zero cancels the entire remaining
order. `cancelPosition` remains an alias for closing a position. Limits are
filled at a favorable opening price or at their limit when touched; after an
intrabar fill, a same-bar stop takes precedence and a take is considered only
at the close. Intrabar fills are recorded at the completed bar's timestamp.
Market actions execute at the first available open after the decision. Stop
and take touches that cannot be ordered resolve in favor of the stop.
Limit, stop and take execution models do not include slippage or spread.
The general simulator retains paid creation fees on cancellation and charges
configured cancellation fees on the cancelled volume. The workspace's linear
fee model has no separate creation or cancellation fee.

The result stores order status records, position marks and unrealized P&L in
the run's JSON snapshot; it does not create separate normalized order/position
tables. `open_positions` contains all remaining positions; the legacy
`open_position` is populated only when exactly one remains. No automatic
liquidation is modeled. When negative balances are not allowed, entries
lacking available margin are rejected.
Market positions are recorded as open when filled; subsequent bar-close marks
precede any next-open execution at the same timestamp. Existing run snapshots
are not rewritten; rerun a backtest to generate corrected position history.

In the DSL, `price=None` means market and ignores `limit`; a priced action must
specify `limit=LIMIT`, `STOP` or `LIMITSTOP`. Trading rules include an
`allows_limit_orders` capability. The runner executes `LIMIT` orders when
allowed; priced `STOP` and `LIMITSTOP`, and order modification or splitting,
remain unsupported.

Tax starts each run with no pre-existing carried losses or withholding credit.
Daily withholding applies to positive daily net realized P&L after fees.
At each local month end, monthly tax on net realized P&L after carried losses
is reduced by withholding credits. Configured losses and unused credits carry
forward; settlements round half-up to the configured currency precision.
Unfinished periods remain pending, and provisional tax is not deducted from
equity until settlement. Open trades contribute no realized profit or tax.

The password comes from the environment, is not saved by the application, and
sessions expire after eight hours or on restart. This is a single-user,
local-only service; do not expose it to a network. Remote deployment needs
stronger authentication and transport security, an access-controlled URL
downloader, and durable job handling. The algorithm editor accepts only the
restricted DSL, not arbitrary uploaded Python.

Genetic optimization drafts can refer to a saved setup and contain numeric
parameter ranges with inclusive, step-aligned endpoints, population size,
generations, seed and fitness criterion. Range endpoints are checked against
the algorithm's parameter schema; proposed candidates must also be validated
individually by a future runner. Optimization execution, progress, partial
results and restart checkpoints are not implemented. Range values support up to
24 digits and 12 decimal places.

Existing results can show recorded equity and closed trades. Their recorded
equity is graphed approximately per account, while the raw result retains
its original values. Historical results do not contain the OHLC data and
decision snapshots needed for a price chart or strategy debugger.

To run the API and browser tests:

```bash
python -m pip install -e '.[api,test-api,test-ui]' pytest
python -m playwright install chromium
python -m pytest tests/test_api
```

Set `PLAYWRIGHT_CHROMIUM_EXECUTABLE` to use an existing compatible Chromium
executable instead of installing Playwright's browser.

The engine supports:

- `NETTING` (one signed position per account/broker/pair) and `HEDGING`
- flat-margin or multiplier leverage, broker fees, close fees, and profitable
  close withholding
- multi-account and multi-pair bar merging
- mark-to-market balance history, realized trades, drawdown, Sharpe ratio,
  recovery factor, R-squared, win rate, and custom metrics
- parallel populations with `SimulationOptimizer` and temporal `k`-folds
- SQLite storage with reproducible account, broker, algorithm, and parameter
  setup metadata
- pending limit orders, configurable SL/TP, explicit cancellation, and expiry
  after a specified number of subsequent candles, with a persisted order audit

### WIN$N parquet quick start

The parquet columns must be `open`, `high`, `low`, and `close`, plus optional
`volume`; use a DatetimeIndex or a `datetime`/`timestamp` column. Obtain a
licensed file from your provider, then run:

```bash
# Or copy/download a provider parquet directly into this location.
python scripts/download_parquet.py "https://provider.example/WIN.parquet" \
  --output 'data/raw/WIN$N.parquet'

python examples/win_sma_simulation.py 'data/raw/WIN$N.parquet' \
  --fast 10 --slow 30 --max-bars 1000
```

The command defaults to **1,000 bars**, stopping Parquet batch decoding before
building the full dataset in memory. `--max-bars 100` makes an even smaller
test. The file must have strictly increasing timestamps: the sample is the
first N physical rows, not a random sample or a full-file sort. Decoding can
still require reading compressed Parquet pages. Downloading a file still
transfers the full file; the limit bounds loading and simulation.

For M15 files with a timezone-aware `DateTime_UTC` column, pass
`--bar-minutes 15 --timestamp-column DateTime_UTC`. Without these options the
example uses M1 and the existing datetime index or default timestamp columns.

The example configures XP, `WIN$NBRL`, a `0.2` price multiplier, `R$155.00`
margin per contract, an `R$0.50` close fee, and 1% withholding on profitable
closes. Results are saved in `data/backtest_results.sqlite3`.

For simultaneous optimization, create one `SimulationRun` per parameter set
and pass the population to `SimulationOptimizer.run_population`. Each
`AlgorithmBinding` owns an algorithm instance: construct a fresh instance when
the same algorithm logic is used on another pair or with another setup.

### Two-candle limit-order smoke test

```bash
python examples/win_sma_simulation.py 'data/raw/WIN$N.parquet' \
  --strategy two-candle-limit --max-bars 1000 \
  --entry-offset 5 --stop-loss-points 10 --take-profit-points 15 \
  --point-size 1 --expire-after-bars 3 --volume 1
```

At each candle close, the latest two completed candles (including the one just
closed) determine the signal: two `close > open` candles place a buy limit
`entry_offset` below the latest close; two `close < open` candles place a sell
limit above it. Mixed candles and dojis do nothing. SL is below and TP above
the buy entry; sell levels are reversed. All distances are multiplied by
`point_size` (1 for WIN points, e.g. 0.0001 for FX pips).

The strategy allows one pending order or position per binding/pair. Limits
cannot fill on their submission candle. They may fill during the next N
candles of that market and expire after the Nth if unfilled. Margin is checked
on fill, not reserved on submission; unaffordable fills are explicitly recorded
as rejected. `TradingAction(CANCEL, order_id=...)` can cancel a binding's own
pending order. Order submission, fill, rejection, expiry and cancellation
events are stored in the result's `order_history` and in SQLite.

OHLC simulation is conservative, not tick-accurate: opening gaps receive price
improvement on limits and opening-price execution on stops. When both SL and
TP are touched with unknown order, SL wins. On an intrabar limit fill, a TP is
only credited if the close proves it occurred after the entry; a limit filled
at the open can use the full candle range. Remaining limits are cancelled and
positions liquidated at the end of the sample.

### Full history in Colab

Open [the Colab notebook](examples/win_limit_orders_colab.ipynb)
([open in Colab](https://colab.research.google.com/github/fabiomsoares/backtest-py/blob/development-refactor/examples/win_limit_orders_colab.ipynb)).
**Commit and push this branch first.** Setup freshly clones the latest
`development-refactor` branch from GitHub and prints the exact commit. It never
uses your local unpushed files. Upload parquet, mount Drive, or configure a
licensed provider URL; no data source is invented or bundled.

Run the bounded smoke-test cell first. Only set `RUN_FULL = True` in the final
Colab cell when ready; it explicitly uses `--max-bars 0` (unlimited).
Full history still retains bars/results in memory and may require a high-RAM
runtime. The sample assumes one-minute bars and Sharpe annualization of 252
sessions of 420 observations; change this for your actual trading session.
Download the SQLite database or save it on Drive before the runtime resets.
No full historical backtest is part of the local test workflow.

### Browse results without a SQLite extension

Every WIN simulation also writes a **standalone HTML report**, by default
next to the database: `data/backtest_results.html`. Open it directly in a
browser, or serve it with Live Server. It needs no external libraries, CDN,
extension, or database connection.

The report includes all metrics, equity/cash curves per account, every closed
trade (including partial closes), position lifecycle and mark-to-market
history, limit-order events, balance history, and the algorithm/broker setup.
Tables have search across all saved rows, sortable columns, and pagination;
pagination does not truncate the saved data. You can also download the full
embedded JSON from the report.

Set a custom report path when running:

```bash
python examples/win_sma_simulation.py 'data/raw/WIN.parquet' \
  --strategy two-candle-limit --max-bars 500 \
  --html data/reports/win-smoke.html
```

Export an existing SQLite run **without rerunning the simulation**, from the
repository root:

```bash
python -m scripts.export_simulation_report data/backtest_results.sqlite3

# Select an older result (otherwise the latest completed result is exported).
python -m scripts.export_simulation_report data/backtest_results.sqlite3 \
  --result-id '<result-uuid>' --output data/reports/selected-run.html
```

Export opens the database read-only. Older runs still show every stored
trade, order event and balance, but entry timestamps and position snapshots
that were not recorded cannot be recovered; the report explicitly identifies
missing history. New runs record entry times, opens, increases, modifications,
partial/final closes and per-bar mark-to-market snapshots. These extra
snapshots increase storage and memory usage for full-history runs.

The Colab notebook also generates the HTML. Download it before resetting the
runtime (`files.download(str(HTML_REPORT))` after importing
`files` from `google.colab`), then browse it locally.

## Usage Examples

### Creating a Custom Strategy

```python
from backtest import BaseStrategy, BacktestContext, TradingOrder, OrderDirection
from backtest.models.market_data import BarData
from decimal import Decimal
from typing import List

class MyCustomStrategy(BaseStrategy):
    """Example custom strategy using event-driven pattern."""

    def __init__(self, param1: int = 10):
        super().__init__(name="MyCustomStrategy")
        self.param1 = param1
        self.position_open = False

    def on_start(self, context: BacktestContext) -> None:
        """Called once at start of backtest - initialize state."""
        self.position_open = False
        print(f"Strategy started with param1={self.param1}")

    def on_bar(self, bar: BarData, context: BacktestContext) -> List[TradingOrder]:
        """
        Called for each bar of data - implement your strategy logic here.

        Returns:
            List of TradingOrder objects to execute
        """
        orders = []

        # Your strategy logic here
        # Example: Buy if price drops below threshold
        if bar.close < Decimal("100") and not self.position_open:
            # Calculate position size
            accounts = context.accounts.get_all()
            if accounts:
                account_id = str(accounts[0].id)
                balance = self.get_account_balance(context, account_id)

                volume = (balance * Decimal("0.95")) / bar.close

                order = self.create_market_order(
                    trading_pair_code=bar.symbol,
                    direction=OrderDirection.LONG,
                    volume=volume,
                    current_price=bar.close,
                    context=context,
                    account_id=account_id,
                )
                orders.append(order)
                self.position_open = True

        # Example: Sell if price rises above threshold
        elif bar.close > Decimal("150") and self.position_open:
            # Close position
            accounts = context.accounts.get_all()
            if accounts:
                agent_id = accounts[0].agent.id
                active_orders = context.orders.get_active_orders(agent_id)
                long_orders = [o for o in active_orders if o.direction == OrderDirection.LONG]

                if long_orders:
                    total_volume = sum(o.volume for o in long_orders)
                    account_id = str(accounts[0].id)

                    order = self.create_market_order(
                        trading_pair_code=bar.symbol,
                        direction=OrderDirection.SHORT,
                        volume=total_volume,
                        current_price=bar.close,
                        context=context,
                        account_id=account_id,
                    )
                    orders.append(order)
                    self.position_open = False

        return orders

    def on_end(self, context: BacktestContext) -> None:
        """Called once at end of backtest - cleanup or final reporting."""
        print("Strategy completed")

# Use your strategy
context = BacktestContext()
setup_example_configuration(context)

strategy = MyCustomStrategy(param1=20)
engine = BacktestEngine(strategy=strategy, context=context)
results = engine.run(data)
```

### Loading Data

The framework accepts any pandas DataFrame with a datetime index and at minimum a 'close' column. Optional columns include 'open', 'high', 'low', 'volume'.

```python
import pandas as pd
import yfinance as yf

# From Yahoo Finance (using yfinance)
data = yf.download('AAPL', start='2020-01-01', end='2023-12-31')

# From CSV file
data = pd.read_csv('data/prices.csv', index_col='date', parse_dates=True)

# From your own data source
data = pd.DataFrame({
    'open': [...],
    'high': [...],
    'low': [...],
    'close': [...],
    'volume': [...]
}, index=pd.date_range('2020-01-01', periods=100))

# Run backtest with your data
results = engine.run(data, symbol="AAPL")
```

### Accessing Backtest Results

```python
# Run backtest
results = engine.run(data, symbol="AAPL")

# Access metrics
print(f"Initial Capital: ${results['initial_capital']:,.2f}")
print(f"Final Balance: ${results['final_balance']:,.2f}")
print(f"Total Return: {results['total_return']:.2f}%")
print(f"Total P&L: ${results['total_pnl']:,.2f}")
print(f"Number of Trades: {results['num_trades']}")
print(f"Win Rate: {results.get('win_rate', 0):.2f}%")
print(f"Max Drawdown: {results.get('max_drawdown', 0):.2f}%")

# Get order history
orders = engine.get_orders()
for order in orders:
    print(f"{order.direction.name} {order.volume} @ ${order.fill_price}")
    print(f"  P&L: ${order.net_pnl}")

# Get balance history
balance_history = engine.get_balance_history()
print(balance_history)

# You can plot with matplotlib
import matplotlib.pyplot as plt
balance_history['balance'].plot(title='Account Balance Over Time')
plt.ylabel('Balance ($)')
plt.show()
```

## Documentation

- [NEW_MODELS.md](docs/NEW_MODELS.md) - Comprehensive guide to production-grade models
- [trading_rules_guide.md](docs/trading_rules_guide.md) - Fee schedules and trading rules
- [order_execution.md](docs/order_execution.md) - Order lifecycle and execution details
- [Examples](examples/) - Working example scripts demonstrating various features

## Development

### Running Tests

```bash
# Install dev dependencies
pip install -e .[dev]

# Run tests
pytest

# Run with coverage
pytest --cov=backtest
```

### Code Quality

```bash
# Format code
black backtest tests examples

# Lint code
flake8 backtest tests

# Type checking
mypy backtest
```

## Roadmap

### Current Features (v0.2.0)
- ✅ Event-driven backtesting engine with on_bar() lifecycle
- ✅ Production-grade models with Decimal precision
- ✅ Realistic fee tracking and order execution
- ✅ Repository pattern for state management (BacktestContext)
- ✅ Comprehensive TradingOrder lifecycle (PENDING → FILLED → CLOSED)
- ✅ Built-in strategies (MA crossover, Momentum, RSI)
- ✅ Performance metrics (return, win rate, max drawdown)
- ✅ Stop-loss and take-profit support
- ✅ Account and broker management
- ✅ LONG and SHORT order support
- ✅ P&L tracking with fees
- ✅ Working examples and comprehensive documentation

### Planned Features
- [ ] Multi-asset portfolio support
- [ ] Options and futures support
- [ ] Advanced order types (limit, stop-limit, trailing stop)
- [ ] Slippage modeling
- [ ] Real-time data support
- [ ] REST API interface (FastAPI)
- [ ] Command-line interface (CLI)
- [ ] Strategy optimization and parameter tuning
- [ ] Walk-forward analysis
- [ ] Monte Carlo simulation
- [ ] Interactive dashboards
- [ ] Database integration
- [ ] Risk management tools (position sizing, portfolio allocation)

## Contributing

Contributions are welcome! Please feel free to submit a Pull Request. For major changes, please open an issue first to discuss what you would like to change.

1. Fork the repository
2. Create your feature branch (`git checkout -b feature/AmazingFeature`)
3. Commit your changes (`git commit -m 'Add some AmazingFeature'`)
4. Push to the branch (`git push origin feature/AmazingFeature`)
5. Open a Pull Request

### Development Setup

```bash
git clone https://github.com/fabiomsoares/backtest-py.git
cd backtest-py
pip install -e .[dev]
pytest
```

## License

This project is licensed under the MIT License - see the [LICENSE](LICENSE) file for details.

## Acknowledgments

- Inspired by popular backtesting frameworks like Backtrader and Zipline
- Built with Python, pandas, NumPy, and matplotlib
- Thanks to all contributors

## Contact

- GitHub: [@fabiomsoares](https://github.com/fabiomsoares)
- Project Link: [https://github.com/fabiomsoares/backtest-py](https://github.com/fabiomsoares/backtest-py)

## Support

If you find this project helpful, please consider giving it a ⭐️ on GitHub!

---

**Note**: This is an educational project for backtesting trading strategies. Past performance does not guarantee future results. Always do your own research before making investment decisions.

## Version History

### v0.2.0 (Current) - Breaking Changes
This release represents a major refactoring with breaking changes:
- **Event-Driven Architecture**: Strategies now use `on_bar()` instead of `generate_signals()`
- **Production Models**: Complete transition to Decimal-based models with realistic fees
- **Repository Pattern**: Introduced BacktestContext for state management
- **Enhanced Order Lifecycle**: Full TradingOrder implementation with P&L tracking
- **Removed**: Old core classes (Order, Portfolio, Position) replaced by production models

To migrate from v0.1.x, see [NEW_MODELS.md](docs/NEW_MODELS.md) for the new API patterns.
