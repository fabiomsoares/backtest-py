"""Domain models for multi-market backtest simulations."""

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal, InvalidOperation
from enum import Enum
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple
from uuid import UUID, uuid4

from backtest.models.financial_entities import Account, TradingPair
from backtest.models.market_data import BarData
from backtest.models.trading_rules import TradingRules


class PositionMode(Enum):
    """Position aggregation mode used by a broker account."""

    NETTING = "NETTING"
    HEDGING = "HEDGING"


class ActionType(Enum):
    """Commands understood by the simulation engine."""

    OPEN = "OPEN"
    CLOSE = "CLOSE"
    MODIFY = "MODIFY"
    CANCEL = "CANCEL"
    SPLIT = "SPLIT"
    MERGE = "MERGE"


class OrderType(str, Enum):
    """Execution behavior for a priced order action."""

    MARKET = "MARKET"
    LIMIT = "LIMIT"
    STOP = "STOP"
    LIMITSTOP = "LIMITSTOP"


@dataclass(frozen=True)
class Parameter:
    """A named algorithm parameter."""

    name: str
    value: Any

    def __post_init__(self) -> None:
        if not self.name or not self.name.strip():
            raise ValueError("parameter name cannot be empty")


@dataclass(frozen=True)
class TradingAction:
    """A causal command produced by an algorithm on the current bar."""

    action_type: ActionType
    volume: Decimal = Decimal("0")
    side: int = 1
    position_id: Optional[UUID] = None
    stop_loss: Optional[Decimal] = None
    take_profit: Optional[Decimal] = None
    metadata: Mapping[str, Any] = field(default_factory=dict)
    limit_price: Optional[Decimal] = None
    order_id: Optional[UUID] = None
    expires_after_bars: Optional[int] = None
    order_type: Optional[OrderType] = None
    other_position_id: Optional[UUID] = None

    def __post_init__(self) -> None:
        try:
            volume = self.volume if isinstance(self.volume, Decimal) else Decimal(str(self.volume))
        except (InvalidOperation, ValueError):
            raise ValueError("volume must be a finite number") from None
        object.__setattr__(self, "volume", volume)
        if self.side not in (-1, 1):
            raise ValueError("side must be 1 (long) or -1 (short)")
        if not self.volume.is_finite() or self.volume < 0:
            raise ValueError("volume must be finite and nonnegative")
        if self.action_type in (ActionType.OPEN, ActionType.SPLIT) and self.volume <= 0:
            raise ValueError("{} volume must be positive".format(self.action_type.value))
        if self.action_type == ActionType.SPLIT and self.position_id is None:
            raise ValueError("SPLIT requires a position_id")
        if self.action_type == ActionType.MERGE and (
            self.position_id is None
            or self.other_position_id is None
            or self.position_id == self.other_position_id
        ):
            raise ValueError("MERGE requires two distinct position IDs")
        if self.action_type == ActionType.MERGE and self.volume != 0:
            raise ValueError("MERGE volume must be zero")
        if self.action_type in (ActionType.SPLIT, ActionType.MERGE) and (
            self.limit_price is not None
            or self.order_id is not None
            or self.order_type is not None
            or self.expires_after_bars is not None
            or self.stop_loss is not None
            or self.take_profit is not None
        ):
            raise ValueError("SPLIT and MERGE do not accept order or protection fields")
        for name in ("limit_price", "stop_loss", "take_profit"):
            value = getattr(self, name)
            if value is not None and (not value.is_finite() or value <= 0):
                raise ValueError("{} must be finite and positive".format(name))
        if self.order_type is not None and not isinstance(self.order_type, OrderType):
            raise ValueError("order_type must be an OrderType")
        if self.order_type not in (None, OrderType.MARKET) and self.limit_price is None:
            raise ValueError("priced order types require a limit_price")
        if self.expires_after_bars is not None:
            if (
                not isinstance(self.expires_after_bars, int)
                or isinstance(self.expires_after_bars, bool)
                or self.expires_after_bars <= 0
            ):
                raise ValueError("expires_after_bars must be a positive integer")
            if self.limit_price is None:
                raise ValueError("expiry requires a limit_price")
        if self.action_type == ActionType.CANCEL and self.order_id is None:
            raise ValueError("CANCEL requires an order_id")


@dataclass(frozen=True)
class PendingOrderSnapshot:
    """A resting limit order, isolated from the engine's mutable state."""

    id: UUID
    account_id: UUID
    broker_id: UUID
    pair_code: str
    algorithm_id: str
    side: int
    volume: Decimal
    limit_price: Decimal
    stop_loss: Optional[Decimal]
    take_profit: Optional[Decimal]
    created_at: datetime
    bars_waited: int
    expires_after_bars: Optional[int]


@dataclass(frozen=True)
class PositionSnapshot:
    """Read-only position information exposed to algorithms."""

    id: UUID
    account_id: UUID
    broker_id: UUID
    pair_code: str
    algorithm_id: str
    signed_volume: Decimal
    entry_price: Decimal
    current_price: Decimal
    unrealized_pnl: Decimal
    stop_loss: Optional[Decimal]
    take_profit: Optional[Decimal]


@dataclass(frozen=True)
class BalanceSnapshot:
    """Point-in-time account balance exposed to algorithms."""

    account_id: UUID
    cash: Decimal
    margin_reserved: Decimal
    available: Decimal
    unrealized_pnl: Decimal
    equity: Decimal


@dataclass(frozen=True)
class AlgorithmStartState:
    """Configuration and account state available before market data is processed."""

    broker_id: UUID
    pair: TradingPair
    account: Account
    balance: BalanceSnapshot
    parameters: Mapping[str, Any]


@dataclass(frozen=True)
class AlgorithmState:
    """The deliberately historical view supplied to an algorithm."""

    timestamp: datetime
    broker_id: UUID
    pair: TradingPair
    account: Account
    current_bar: BarData
    history: Tuple[BarData, ...]
    market_history: Mapping[Tuple[UUID, str], Tuple[BarData, ...]]
    balance: BalanceSnapshot
    positions: Tuple[PositionSnapshot, ...]
    parameters: Mapping[str, Any]
    pending_orders: Tuple[PendingOrderSnapshot, ...] = ()
    timeframes: Mapping[str, BarData] = field(default_factory=dict)
    partial_timeframes: Mapping[str, BarData] = field(default_factory=dict)


class Algorithm:
    """Base class for stateful event-driven algorithms."""

    name = "Algorithm"

    def on_start(self, state: AlgorithmStartState) -> None:
        """Initialize or reset algorithm state before a run."""

    def on_bar(self, state: AlgorithmState) -> Iterable[TradingAction]:
        """Return actions based only on information in ``state``."""
        return ()

    def on_market_open(self, state: AlgorithmState) -> Iterable[TradingAction]:
        """Handle base-bar opens in the causal runner (for schedules, not OHLC signals)."""
        return ()

    def on_order_filled(self, record: Mapping[str, Any]) -> None:
        """Observe a confirmed order fill in the causal runner."""

    def on_trade_closed(self, record: Mapping[str, Any]) -> None:
        """Observe realized P&L in the causal runner, before the next decision."""

    def on_end(self) -> None:
        """Finalize algorithm state after a run."""


@dataclass(frozen=True)
class AlgorithmBinding:
    """Assigns an algorithm instance to one account and broker trading pair."""

    account_id: UUID
    broker_id: UUID
    pair_code: str
    algorithm: Algorithm
    parameters: Tuple[Parameter, ...] = ()
    id: str = ""

    def __post_init__(self) -> None:
        if not self.id:
            object.__setattr__(
                self,
                "id",
                "{}:{}:{}".format(self.algorithm.name, self.broker_id, self.pair_code),
            )

    @property
    def parameter_values(self) -> Dict[str, Any]:
        return {parameter.name: parameter.value for parameter in self.parameters}


@dataclass(frozen=True)
class SimulationAccount:
    """Runtime account configuration layered over the existing account."""

    account: Account
    initial_balance: Decimal
    position_mode: PositionMode = PositionMode.NETTING
    id: UUID = field(default_factory=uuid4)

    def __post_init__(self) -> None:
        if self.initial_balance < 0:
            raise ValueError("initial_balance cannot be negative")

    @property
    def account_id(self) -> UUID:
        return self.account.id


@dataclass
class SimulationContext:
    """Baseline data and configuration from which isolated runs are created."""

    accounts: List[SimulationAccount]
    trading_pairs: List[TradingPair]
    trading_rules: List[TradingRules]
    market_data: Mapping[Tuple[UUID, str], List[BarData]]
    bindings: List[AlgorithmBinding]
    stop_on_negative_balance: bool = True
    periods_per_year: int = 252
    custom_metric: Optional[Any] = None
    id: UUID = field(default_factory=uuid4)

    def __post_init__(self) -> None:
        if not self.accounts:
            raise ValueError("at least one account is required")
        if not self.bindings:
            raise ValueError("at least one algorithm binding is required")
        if not self.market_data:
            raise ValueError("market_data cannot be empty")

    def binding_key(self, binding: AlgorithmBinding) -> Tuple[UUID, str]:
        return binding.broker_id, binding.pair_code


@dataclass(frozen=True)
class SimulationRun:
    """One immutable setup to execute against a simulation context."""

    context_id: UUID
    bindings: Tuple[AlgorithmBinding, ...]
    population: int = 0
    generation: int = 0
    fold: Optional[int] = None
    label: str = ""
    metadata: Mapping[str, Any] = field(default_factory=dict)
    id: UUID = field(default_factory=uuid4)


@dataclass(frozen=True)
class SimulationResult:
    """Serializable result of a simulation run."""

    run: SimulationRun
    payoff: Decimal
    metrics: Mapping[str, Any]
    balance_history: Tuple[Mapping[str, Any], ...]
    trades: Tuple[Mapping[str, Any], ...]
    completed_at: datetime
    stopped_early: bool = False
    context_snapshot: Mapping[str, Any] = field(default_factory=dict)
    id: UUID = field(default_factory=uuid4)
    order_history: Tuple[Mapping[str, Any], ...] = ()
    position_history: Tuple[Mapping[str, Any], ...] = ()
