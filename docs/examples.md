# Examples

This document provides various examples of using the backtest-py framework.

## RangePositionEA parity study

Open [win_range_position_parity.ipynb](../examples/win_range_position_parity.ipynb)
in this checkout's Jupyter environment, or
[open it in Colab](https://colab.research.google.com/github/fabiomsoares/backtest-py/blob/development-refactor/examples/win_range_position_parity.ipynb).
Run cells in order. Colab installs dependencies, then force-reinstalls only
`backtest-py[api]` from `GIT_REF` (`development-refactor` by default), without
using the package cache or reinstalling dependencies. This refreshes code even
when the project version is unchanged. The import cell verifies that
`coverage_days` accepts `execution_start` before reading reference inputs.
If it reports an older loaded engine, choose **Runtime > Restart session**
and run all cells again: pip cannot replace already-imported Python objects.
The notebook prompts for the original MT5 `.log` and
`.set` files; uploaded filenames may differ from the originals. Push changes to
that ref before using the link, and use a fresh runtime if you change refs.
Colab needs no checkout or Drive mount; uploads and data caches are temporary.
Local execution does not install packages and uses `~/Downloads` by default;
set `LOG_PATH` and `SET_PATH` to override the reference attachments.
For interactive charts locally, install the notebook extra with
`pip install -e '.[api,notebook]'`; Colab installs Plotly if needed.
The notebook downloads and caches the supplied M1/M15
parquet files, shows settings differences, excludes incomplete sessions, and
compares entries, outcomes, timestamps, and BRL P&L against the log.

The notebook removes the flat 18:30 bars from the M15 signal history. The MT5
tester history behind the reference log does not have them, and keeping them
shortens the period covered by the 130-bar lookback, changing some signals.

The last notebook section runs the same parameters over the whole M15 history,
using M15 bars for execution too and assuming the stop fills first when one bar
reaches both levels. It reports the results, browses the trades, and groups them
by signal score, signal candle close minus open, entry time, and channel width.

## RangePositionEA profitable zones

[win_range_position_zones.ipynb](../examples/win_range_position_zones.ipynb)
([Colab](https://colab.research.google.com/github/fabiomsoares/backtest-py/blob/development-refactor/examples/win_range_position_zones.ipynb))
studies entry time, signal candle close minus open, and channel width on the M15
history. It draws 3D zone maps, applies thresholds at signal time, sweeps
threshold combinations, and picks thresholds using earlier years only. A fast
simulator is checked trade by trade against the engine inside the notebook.

[win_range_position_optimizer.ipynb](../examples/win_range_position_optimizer.ipynb)
([Colab](https://colab.research.google.com/github/fabiomsoares/backtest-py/blob/development-refactor/examples/win_range_position_optimizer.ipynb))
backtests a grid of settings (about 5 million by default) on a chosen day or week
in parallel with numba, ranks the distinct outcomes, shows which values work,
and runs a weekly walk-forward. `evaluate(candidates, market)` accepts any table
of settings, so it can serve as the fitness function of a genetic optimizer.

`RangePositionAlgorithm` and `RangePositionSettings` implement the EA's
unclamped normalized range score using the N candles preceding the evaluated
completed candle. They support trend/countertrend, threshold crossing, entry
schedules (including overnight), daily confirmed-entry/win/loss limits,
netting/hedging exposure caps, outward tick-rounded protections, and hard close
at the first available M1 open at or after the configured time.

Use `run_momentum(..., custom_algorithm=strategy, execution_policy=strategy,
signal_bars=m15_bars)` with M1 execution bars. Independent signal history is
published only when a new M15 candle starts; the forming candle is excluded.
The first execution open initializes the signal cursor without a decision,
as in EA startup. Supply preceding M15 history for warmup. The causal runner's
`on_market_open`, `on_order_filled`, and `on_trade_closed` hooks enable schedules
and daily limits without consulting future bars. These hooks are not dispatched
by the separate legacy `BacktestEngine` or `SimulationEngine`.

`LinearExecutionRules.spread` defaults to zero and models bid OHLC with ask =
bid + spread. For WIN exchange data, use `protection_basis="last"` to trigger
SL/TP on unadjusted Last OHLC; the default `"quote"` preserves existing behavior.
This follows [MT5's exchange protection rules](https://www.metatrader5.com/en/mobile-trading/iphone/help/trade/general_concept/order_types).
M1 intrabar exits remain conservatively stop-first and are recorded at the M1
close, not at invented tick timestamps. Spread is constant; original per-bar
quotes, MT5 tick ordering, partial exchange fills, broker stop-correction
retries, and live contract rollover are not reproduced.

The default smoke period is December 1–29, 2026, inclusive, using every complete
overlapping session (`SMOKE_DAYS = None`). The provided M15 file ends on
December 23, so later requested dates cannot be tested; the notebook reports
the actual selected range separately from the requested dates.
M1 completeness is required from the logged 09:30 entry start through 17:30;
missing M1 bars before entries are allowed do not invalidate an otherwise
complete session, since independent M15 data provides the signals. M15 signal
coverage and preceding lookback history are still required.
It does not attest the full log: the provided M1 data lacks 2022 and early
2023, M15 ends December 23, 2026, and exact intraminute timestamps are unavailable.
Change inclusive `FIRST_DAY` / `LAST_DAY` bounds to select another period.
Set `SMOKE_DAYS` to a positive integer only if you want to cap eligible sessions.
The notebook plots marked-to-market equity and cash, and closed engine-trade
net P&L against entry score, signed signal-candle close minus open, local entry
minute, and preceding-channel width. A score/width heatmap shows mean P&L and
trade counts; hover, zoom, and legend selection are interactive. Scores and
channels use the fixed logged lookback, not an optimization. Results describe
the selected in-sample, complete sessions, not evidence of future profitability;
check sample sizes and validate promising regions out of sample.
The M15 trade-comparison viewer browses eligible sessions with a date picker,
previous/next buttons, and a session slider. It overlays engine and MT5 entry
and exit prices, including unmatched trades, with volume. Hover shows reported
timestamps and match status; symbols are slightly offset within their M15 bars
for visibility. Timestamps are not reconstructed from the OHLC bars.
The notebook uses the log's 09:30 start and WIN$N execution rather than the
preset's 09:00 start and WING27 execution. No fees or tax are applied because
the log's final gain reconciles exactly to traded points × BRL 0.20.

## Basic Examples

### 1. Simple Moving Average Strategy

```python
from backtest import BacktestEngine
from backtest.strategies import MovingAverageStrategy
from backtest.data import DataLoader

# Load data
loader = DataLoader()
data = loader.load_yahoo('AAPL', start='2020-01-01', end='2023-12-31')

# Create strategy
strategy = MovingAverageStrategy(fast_window=20, slow_window=50)

# Run backtest
engine = BacktestEngine(strategy=strategy, initial_capital=100000)
results = engine.run(data)

# Print results
print(f"Total Return: {results['total_return']:.2f}%")
print(f"Sharpe Ratio: {results['sharpe_ratio']:.3f}")
```

### 2. Momentum Strategy

```python
from backtest.strategies import MomentumStrategy

strategy = MomentumStrategy(lookback_period=20, threshold=2.0)
engine = BacktestEngine(strategy=strategy, initial_capital=50000, commission=0.001)

results = engine.run(data)
```

## Custom Strategy Examples

### 3. RSI Strategy

```python
import pandas as pd
import numpy as np
from backtest import BaseStrategy

class RSIStrategy(BaseStrategy):
    def __init__(self, period=14, oversold=30, overbought=70):
        super().__init__()
        self.period = period
        self.oversold = oversold
        self.overbought = overbought
    
    def calculate_rsi(self, prices):
        delta = prices.diff()
        gain = delta.where(delta > 0, 0).rolling(window=self.period).mean()
        loss = -delta.where(delta < 0, 0).rolling(window=self.period).mean()
        rs = gain / loss
        return 100 - (100 / (1 + rs))
    
    def generate_signals(self, data):
        signals = pd.DataFrame(index=data.index)
        signals['rsi'] = self.calculate_rsi(data['close'])
        
        signals['position'] = 0
        signals.loc[signals['rsi'] < self.oversold, 'position'] = 1
        signals.loc[signals['rsi'] > self.overbought, 'position'] = 0
        signals['position'] = signals['position'].replace(0, np.nan).ffill().fillna(0)
        
        signals['signal'] = signals['position'].diff()
        return signals[['signal']]

# Use the strategy
strategy = RSIStrategy(period=14, oversold=30, overbought=70)
engine = BacktestEngine(strategy=strategy)
results = engine.run(data)
```

### 4. Bollinger Bands Strategy

```python
class BollingerBandsStrategy(BaseStrategy):
    def __init__(self, period=20, num_std=2):
        super().__init__()
        self.period = period
        self.num_std = num_std
    
    def generate_signals(self, data):
        signals = pd.DataFrame(index=data.index)
        
        # Calculate Bollinger Bands
        signals['ma'] = data['close'].rolling(window=self.period).mean()
        signals['std'] = data['close'].rolling(window=self.period).std()
        signals['upper'] = signals['ma'] + (signals['std'] * self.num_std)
        signals['lower'] = signals['ma'] - (signals['std'] * self.num_std)
        
        # Generate signals
        signals['signal'] = 0
        signals.loc[data['close'] < signals['lower'], 'signal'] = 1  # Buy
        signals.loc[data['close'] > signals['upper'], 'signal'] = -1  # Sell
        
        return signals[['signal']]
```

## Advanced Examples

### 5. Multi-Asset Portfolio

```python
# TODO: Implement multi-asset support
# This is a placeholder for future functionality
```

### 6. Walk-Forward Analysis

```python
from backtest.utils import split_train_test

# Split data
train_data, test_data = split_train_test(data, train_ratio=0.7)

# Train on first period
strategy = MovingAverageStrategy(fast_window=20, slow_window=50)
engine = BacktestEngine(strategy=strategy)
train_results = engine.run(train_data)

# Test on second period
engine2 = BacktestEngine(strategy=strategy)
test_results = engine2.run(test_data)

print("Train Return:", train_results['total_return'])
print("Test Return:", test_results['total_return'])
```

### 7. Parameter Optimization

```python
import pandas as pd

results = []

for fast in range(10, 30, 5):
    for slow in range(40, 100, 10):
        strategy = MovingAverageStrategy(fast_window=fast, slow_window=slow)
        engine = BacktestEngine(strategy=strategy)
        result = engine.run(data)
        
        results.append({
            'fast': fast,
            'slow': slow,
            'return': result['total_return'],
            'sharpe': result.get('sharpe_ratio', 0)
        })

results_df = pd.DataFrame(results)
best = results_df.loc[results_df['sharpe'].idxmax()]
print(f"Best parameters: fast={best['fast']}, slow={best['slow']}")
print(f"Best Sharpe: {best['sharpe']:.3f}")
```

### 8. Visualizing Results

```python
from backtest.visualization import (
    plot_portfolio_value,
    plot_returns,
    plot_drawdown
)

# Run backtest
strategy = MovingAverageStrategy()
engine = BacktestEngine(strategy=strategy)
results = engine.run(data)

# Get history
portfolio_history = engine.get_portfolio_history()
returns = portfolio_history['total_value'].pct_change()

# Create plots
plot_portfolio_value(portfolio_history['total_value'])
plot_returns(returns)
plot_drawdown(returns)
```

### 9. Generating Reports

```python
from backtest.visualization import generate_report
from backtest.metrics import PerformanceMetrics

# Run backtest
strategy = MovingAverageStrategy()
engine = BacktestEngine(strategy=strategy)
results = engine.run(data)

# Calculate detailed metrics
portfolio_history = engine.get_portfolio_history()
transactions = engine.get_transactions()

metrics_calc = PerformanceMetrics(
    portfolio_values=portfolio_history['total_value'],
    transactions=transactions,
    initial_capital=100000
)

all_metrics = metrics_calc.calculate_all()

# Print summary
metrics_calc.print_summary()

# Generate text report
report = generate_report(all_metrics, portfolio_history, transactions)
print(report)

# Save to file
with open('backtest_report.txt', 'w') as f:
    f.write(report)
```

### 10. Using with Google Colab

```python
# Install from GitHub
!pip install git+https://github.com/fabiomsoares/backtest-py.git

# Import and use
from backtest import BacktestEngine
from backtest.strategies import MovingAverageStrategy
from backtest.data import DataLoader

# Load data
loader = DataLoader()
data = loader.load_yahoo('AAPL', start='2022-01-01', end='2023-12-31')

# Run backtest
strategy = MovingAverageStrategy()
engine = BacktestEngine(strategy=strategy)
results = engine.run(data)

# Display results
from backtest.visualization import plot_portfolio_value
import matplotlib.pyplot as plt

plot_portfolio_value(engine.get_portfolio_history()['total_value'])
plt.show()

print(f"Total Return: {results['total_return']:.2f}%")
```

## See Also

- [Getting Started Guide](getting_started.md)
- [API Reference](api_reference.md)
- Example scripts in [examples/](../examples/) directory
