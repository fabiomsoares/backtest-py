"""Causal single-market execution for the workspace runner."""

from dataclasses import asdict, dataclass, replace
from bisect import bisect_right
from datetime import datetime, time, timedelta, timezone
from decimal import Decimal
from typing import Any, Dict, List, Optional, Protocol, Sequence, Tuple
from uuid import UUID, uuid4

from backtest.core.market_clock import ScheduledEvent, market_clock
from backtest.core.timeframes import TimeframeAggregator
from backtest.core.tax_ledger import DailyTaxSettlement, TaxLedger, TaxPolicy, TaxSettlement
from backtest.models.financial_entities import Account, TradingPair
from backtest.models.market_data import BarData
from backtest.models.simulation import (
    ActionType,
    Algorithm,
    AlgorithmStartState,
    AlgorithmState,
    BalanceSnapshot,
    OrderType,
    PendingOrderSnapshot,
    PositionMode,
    PositionSnapshot,
    TradingAction,
)
from backtest.strategies.dsl_algorithm import DSLAlgorithm
from backtest.strategies.one_bar_momentum import OneBarMomentumAlgorithm


@dataclass(frozen=True)
class LinearExecutionRules:
    tick_size: Decimal
    tick_value: Decimal
    margin_per_contract: Decimal
    round_trip_fee_per_contract: Decimal
    allows_limit_orders: bool = True
    spread: Decimal = Decimal("0")
    protection_basis: str = "quote"

    def __post_init__(self) -> None:
        for value in (self.tick_size, self.tick_value):
            if not value.is_finite() or value <= 0:
                raise ValueError("tick size and value must be positive and finite")
        for value in (self.margin_per_contract, self.round_trip_fee_per_contract, self.spread):
            if not value.is_finite() or value < 0:
                raise ValueError("margin and fee must be nonnegative and finite")
        if not isinstance(self.allows_limit_orders, bool):
            raise ValueError("allows_limit_orders must be a boolean")
        if self.protection_basis not in ("quote", "last"):
            raise ValueError("protection_basis must be quote or last")


class ExecutionPolicy(Protocol):
    """Prepare entries at the next base-bar open and protections at the actual fill."""

    cancel_pending_on_fill: bool

    def prepare_order(self, action: TradingAction, open_price: Decimal) -> TradingAction: ...

    def prepare_fill(self, action: TradingAction, fill_price: Decimal) -> TradingAction: ...


@dataclass
class _Position:
    id: UUID
    entry_price: Decimal
    opened_at: datetime
    volume: Decimal
    side: int
    stop_loss: Optional[Decimal]
    take_profit: Optional[Decimal]


@dataclass
class _RestingOrder:
    id: UUID
    action: TradingAction
    created_at: datetime
    record: Dict[str, Any]
    bars_waited: int = 0


def run_momentum(
    bars: Sequence[BarData],
    account: Account,
    pair: TradingPair,
    volume: Decimal,
    rules: LinearExecutionRules,
    tax_policy: TaxPolicy,
    end: datetime,
    allow_negative_balance: bool,
    algorithm_source: Optional[str] = None,
    working_timeframe_minutes: Optional[int] = None,
    position_mode: PositionMode = PositionMode.NETTING,
    *,
    custom_algorithm: Optional[Algorithm] = None,
    execution_policy: Optional[ExecutionPolicy] = None,
    signal_bars: Optional[Sequence[BarData]] = None,
) -> Dict[str, Any]:
    """Run completed-bar decisions at subsequent opens, retaining final exposure.

    An execution policy can prepare open actions and cancel other resting orders
    after a successful entry. Intrabar fills are recorded at the base-bar close.
    Optional independent signal bars are published at the first base open in a
    new signal candle, excluding that forming candle. The first open initializes
    the signal cursor, matching an EA attached before the next candle. Signal
    history may precede the execution sample. Prices are bid OHLC; spread is
    added to buy entries and short exits. ``protection_basis='last'`` uses
    unadjusted OHLC to trigger exchange protections, rather than the exit quote.
    """
    if not bars:
        raise ValueError("the selected period contains no bars")
    if end.tzinfo is None or end.utcoffset() is None:
        raise ValueError("end must be timezone-aware")
    end = end.astimezone(timezone.utc)
    if not volume.is_finite() or volume <= 0:
        raise ValueError("volume must be positive and finite")
    if not isinstance(position_mode, PositionMode):
        raise ValueError("position_mode must be a PositionMode")
    for bar in bars:
        if bar.symbol != pair.pair_code:
            raise ValueError("bar symbol does not match the trading pair")
        if bar.timestamp.tzinfo is None or bar.timestamp.utcoffset() is None:
            raise ValueError("bar timestamps must be timezone-aware")
        if bar.timestamp.astimezone(timezone.utc) >= end:
            raise ValueError("bar starts must precede the end boundary")
        if any(
            not price.is_finite() or price <= 0
            for price in (bar.open, bar.high, bar.low, bar.close)
        ):
            raise ValueError("bar prices must be positive and finite")
        if not bar.volume.is_finite() or bar.volume < 0:
            raise ValueError("bar volume must be nonnegative and finite")

    if custom_algorithm is not None and algorithm_source is not None:
        raise ValueError("provide either custom_algorithm or algorithm_source, not both")
    if custom_algorithm is not None:
        algorithm = custom_algorithm
    elif algorithm_source is not None:
        algorithm = DSLAlgorithm(algorithm_source)
    else:
        algorithm = OneBarMomentumAlgorithm()
    working_minutes = (
        bars[0].timeframe.multiplier
        if working_timeframe_minutes is None
        else working_timeframe_minutes
    )
    if (
        not isinstance(working_minutes, int)
        or isinstance(working_minutes, bool)
        or working_minutes <= 0
    ):
        raise ValueError("working timeframe must be a positive number of minutes")
    requested_timeframes = {"{}m".format(working_minutes): working_minutes}
    if isinstance(algorithm, DSLAlgorithm):
        requested_timeframes.update(algorithm.timeframe_references)
    aggregators = {
        key: TimeframeAggregator(minutes) for key, minutes in requested_timeframes.items()
    }
    signal_starts = []
    if signal_bars is not None:
        if not signal_bars:
            raise ValueError("signal_bars cannot be empty")
        for signal_bar in signal_bars:
            if signal_bar.symbol != pair.pair_code:
                raise ValueError("signal bar symbol does not match the trading pair")
        # Reuse the clock's timezone, timeframe and chronological validation.
        next(market_clock({(account.broker.id, pair.pair_code): signal_bars}))
        signal_starts = [bar.timestamp.astimezone(timezone.utc) for bar in signal_bars]
    signal_cursor: Optional[int] = None
    binding_id = "one-bar-momentum"
    parameters = {"binding_id": binding_id, "volume": volume, "position_mode": position_mode}
    cash = account.initial_balance
    last_price: Optional[Decimal] = None
    open_positions: List[_Position] = []
    queued: List[Tuple[TradingAction, Dict[str, Any]]] = []
    resting: List[_RestingOrder] = []
    trades: List[Dict[str, Any]] = []
    orders: List[Dict[str, Any]] = []
    positions: List[Dict[str, Any]] = []
    balances: List[Dict[str, Any]] = []
    settlements: List[Dict[str, Any]] = []
    ledger = TaxLedger(tax_policy)

    def cancel_resting(timestamp: datetime) -> None:
        for order in resting:
            order.record.update(
                status="cancelled", cancelled_at=timestamp.isoformat(), reason="position_opened"
            )
            mark_pending(order.record, timestamp, "CANCELLED", reason="position_opened")
        resting.clear()

    def apply_settlements(items: Sequence[TaxSettlement]) -> None:
        nonlocal cash
        for settlement in items:
            cash -= (
                settlement.withholding
                if isinstance(settlement, DailyTaxSettlement)
                else settlement.cash_due
            )
            settlements.append({"type": type(settlement).__name__, **asdict(settlement)})

    def pnl(position: _Position, price: Decimal, quantity: Optional[Decimal] = None) -> Decimal:
        return (
            (price - position.entry_price)
            * (position.volume if quantity is None else quantity)
            * position.side
            * rules.tick_value
            / rules.tick_size
        )

    def values() -> Tuple[Decimal, Decimal, Decimal]:
        margin = sum((p.volume * rules.margin_per_contract for p in open_positions), Decimal("0"))
        unrealized = (
            sum((pnl(p, exit_quote(p, last_price)) for p in open_positions), Decimal("0"))
            if last_price is not None
            else Decimal("0")
        )
        return margin, unrealized, cash + unrealized

    def balance() -> BalanceSnapshot:
        margin, unrealized, equity = values()
        return BalanceSnapshot(account.id, cash, margin, equity - margin, unrealized, equity)

    def record_balance(timestamp: datetime) -> None:
        state = balance()
        balances.append(
            {
                "timestamp": timestamp.isoformat(),
                "account_id": str(account.id),
                "cash": str(state.cash),
                "margin_reserved": str(state.margin_reserved),
                "available": str(state.available),
                "unrealized_pnl": str(state.unrealized_pnl),
                "equity": str(state.equity),
            }
        )

    def mark(
        position: _Position, timestamp: datetime, price: Decimal, status: str, **details: Any
    ) -> None:
        closed = status == "CLOSED"
        positions.append(
            {
                "timestamp": timestamp.isoformat(),
                "position_id": str(position.id),
                "status": status,
                "signed_volume": str(Decimal("0") if closed else position.volume * position.side),
                "entry_price": str(position.entry_price),
                "current_price": str(price),
                "unrealized_pnl": str(Decimal("0") if closed else pnl(position, price)),
                "stop_loss": (
                    str(position.stop_loss)
                    if position.stop_loss is not None and not closed
                    else None
                ),
                "take_profit": (
                    str(position.take_profit)
                    if position.take_profit is not None and not closed
                    else None
                ),
                "stop_order_type": (
                    "STOP" if position.stop_loss is not None and not closed else None
                ),
                "take_profit_order_type": (
                    ("LIMIT" if rules.allows_limit_orders else "STOP")
                    if position.take_profit is not None and not closed
                    else None
                ),
                **details,
            }
        )

    def mark_pending(
        record: Dict[str, Any], timestamp: datetime, status: str, **details: Any
    ) -> None:
        positions.append(
            {
                "timestamp": timestamp.isoformat(),
                "position_id": record["position_id"],
                "order_id": record["order_id"],
                "status": status,
                "signed_volume": str(Decimal(record["size"]) * record["direction"]),
                "entry_price": record.get("limit_price"),
                "current_price": None,
                "unrealized_pnl": None,
                "stop_loss": record.get("stop_loss"),
                "take_profit": record.get("take_profit"),
                **details,
            }
        )

    def close_position(
        position: _Position, quantity: Decimal, price: Decimal, timestamp: datetime, reason: str
    ) -> None:
        nonlocal cash
        if quantity <= 0 or quantity > position.volume:
            raise ValueError("close rejected: invalid position volume")
        gross = pnl(position, price, quantity)
        fees = rules.round_trip_fee_per_contract * quantity
        net = gross - fees
        apply_settlements(ledger.record(timestamp, net))
        cash += net
        if reason in ("stop_loss", "take_profit"):
            orders.append(
                {
                    "order_id": str(uuid4()),
                    "action": "CLOSE",
                    "created_at": timestamp.isoformat(),
                    "checked_at": timestamp.isoformat(),
                    "filled_at": timestamp.isoformat(),
                    "status": "filled",
                    "position_id": str(position.id),
                    "size": str(quantity),
                    "direction": -position.side,
                    "price": str(price),
                    "reason": reason,
                    "order_type": (
                        "STOP"
                        if reason == "stop_loss" or not rules.allows_limit_orders
                        else "LIMIT"
                    ),
                }
            )
        trades.append(
            {
                "position_id": str(position.id),
                "opened_at": position.opened_at.isoformat(),
                "timestamp": timestamp.isoformat(),
                "pair_code": pair.pair_code,
                "side": position.side,
                "volume": str(quantity),
                "entry_price": str(position.entry_price),
                "exit_price": str(price),
                "gross_pnl": str(gross),
                "close_fees": str(fees),
                "net_pnl": str(net),
                "reason": reason,
            }
        )
        position.volume -= quantity
        status = "CLOSED" if position.volume == 0 else "PARTIALLY_CLOSED"
        mark(position, timestamp, price, status, realized_pnl=str(net), reason=reason)
        if position.volume == 0:
            open_positions.remove(position)
        algorithm.on_trade_closed(dict(trades[-1]))

    def exit_quote(position: _Position, price: Decimal) -> Decimal:
        return price + (rules.spread if position.side < 0 else Decimal("0"))

    def at_price(position: _Position, price: Decimal, timestamp: datetime) -> bool:
        stop, take = position.stop_loss, position.take_profit
        is_long = position.side > 0
        trigger = (
            price - rules.spread if rules.protection_basis == "last" and not is_long else price
        )
        reason = None
        if stop is not None and (trigger <= stop if is_long else trigger >= stop):
            reason = "stop_loss"
        elif take is not None and (trigger >= take if is_long else trigger <= take):
            reason = "take_profit"
        if reason is None:
            return False
        close_position(position, position.volume, price, timestamp, reason)
        return True

    def bar_exit(
        position: _Position, bar: BarData, timestamp: datetime, intrabar_fill: bool = False
    ) -> None:
        is_long = position.side > 0
        stop, take = position.stop_loss, position.take_profit
        low, high, closing = (
            exit_quote(position, price) if rules.protection_basis == "quote" else price
            for price in (bar.low, bar.high, bar.close)
        )
        if stop is not None and (low <= stop if is_long else high >= stop):
            close_position(position, position.volume, stop, timestamp, "stop_loss")
        elif take is not None:
            favorable = closing if intrabar_fill else (high if is_long else low)
            if favorable >= take if is_long else favorable <= take:
                close_position(position, position.volume, take, timestamp, "take_profit")

    def find_position(identifier: Optional[UUID]) -> _Position:
        position = next((p for p in open_positions if p.id == identifier), None)
        if position is None:
            raise ValueError("position not found for account, broker and pair")
        return position

    def validate_protection(action: TradingAction, price: Decimal) -> None:
        if action.stop_loss is not None and (price - action.stop_loss) * action.side <= 0:
            raise ValueError("stop_loss must be on the losing side of entry")
        if action.take_profit is not None and (action.take_profit - price) * action.side <= 0:
            raise ValueError("take_profit must be on the profitable side of entry")

    def fill_open(
        action: TradingAction, price: Decimal, timestamp: datetime, record: Dict[str, Any]
    ) -> Optional[_Position]:
        existing = (
            open_positions[0] if position_mode == PositionMode.NETTING and open_positions else None
        )
        opposite = existing is not None and existing.side != action.side
        closing = (
            min(existing.volume, action.volume)
            if opposite and existing is not None
            else Decimal("0")
        )
        if existing is None or (opposite and action.volume > closing):
            if action.limit_price is None:
                validate_protection(action, price)
        current_margin = sum(
            (p.volume * rules.margin_per_contract for p in open_positions), Decimal("0")
        )
        current_pnl = sum((pnl(p, price) for p in open_positions), Decimal("0"))
        resulting_margin = current_margin + rules.margin_per_contract * (
            action.volume
            if existing is None
            else (action.volume if not opposite else action.volume - 2 * closing)
        )
        realized = (
            (pnl(existing, price, closing) - rules.round_trip_fee_per_contract * closing)
            if existing is not None and closing
            else Decimal("0")
        )
        removed_unrealized = (
            pnl(existing, price, closing) if existing is not None and closing else Decimal("0")
        )
        projected_equity = cash + realized + current_pnl - removed_unrealized
        if not allow_negative_balance and projected_equity < resulting_margin:
            record["status"] = "rejected_insufficient_margin"
            mark_pending(record, timestamp, "REJECTED", reason="insufficient_margin")
            return None
        if opposite and existing is not None:
            close_position(existing, closing, price, timestamp, "signal")
            remaining = action.volume - closing
            if remaining == 0:
                mark_pending(record, timestamp, "FILLED", filled_position_id=str(existing.id))
                record["position_id"] = str(existing.id)
                return existing if existing in open_positions else None
            action = replace(action, volume=remaining)
            existing = None
        if existing is None:
            position = _Position(
                UUID(record["position_id"]),
                price,
                timestamp,
                action.volume,
                action.side,
                action.stop_loss,
                action.take_profit,
            )
            open_positions.append(position)
            mark(position, timestamp, price, "OPEN", order_id=record["order_id"])
        else:
            total = existing.volume + action.volume
            existing.entry_price = (
                existing.entry_price * existing.volume + price * action.volume
            ) / total
            existing.volume = total
            existing.stop_loss, existing.take_profit = action.stop_loss, action.take_profit
            position = existing
            mark_pending(record, timestamp, "FILLED", filled_position_id=str(position.id))
            mark(position, timestamp, price, "INCREASED", order_id=record["order_id"])
        record["position_id"] = str(position.id)
        return position

    def execute(
        action: TradingAction, record: Dict[str, Any], price: Decimal, timestamp: datetime
    ) -> None:
        record["checked_at"], record["price"] = timestamp.isoformat(), str(price)
        position: Optional[_Position] = None
        if action.action_type == ActionType.OPEN:
            if action.side > 0:
                price += rules.spread
                record["price"] = str(price)
            if execution_policy is not None:
                action = execution_policy.prepare_order(action, price)
            if action.limit_price is not None:
                if not rules.allows_limit_orders:
                    raise ValueError("limit orders are forbidden by trading rules")
                if action.order_type not in (None, OrderType.LIMIT):
                    raise ValueError("only limit orders are supported")
                validate_protection(action, action.limit_price)
                resting.append(_RestingOrder(UUID(record["order_id"]), action, timestamp, record))
                record["limit_price"] = str(action.limit_price)
                record["stop_loss"] = (
                    str(action.stop_loss) if action.stop_loss is not None else None
                )
                record["take_profit"] = (
                    str(action.take_profit) if action.take_profit is not None else None
                )
                mark_pending(record, timestamp, "PENDING")
                return
            if execution_policy is not None:
                action = execution_policy.prepare_fill(action, price)
            position = fill_open(action, price, timestamp, record)
            if record["status"] == "rejected_insufficient_margin":
                return
            if execution_policy is not None and execution_policy.cancel_pending_on_fill:
                cancel_resting(timestamp)
        elif action.action_type == ActionType.CANCEL:
            order = next((item for item in resting if item.id == action.order_id), None)
            if order is None:
                raise ValueError("cancel rejected: no matching pending order")
            cancelled = action.volume or order.action.volume
            if cancelled > order.action.volume:
                raise ValueError("cancel rejected: requested volume exceeds pending order volume")
            remaining = order.action.volume - cancelled
            record.update(
                position_id=order.record["position_id"],
                target_order_id=str(order.id),
                reason="requested",
            )
            record["cancelled_volume"] = str(cancelled)
            record["remaining_volume"] = str(remaining)
            if remaining:
                order.action = replace(order.action, volume=remaining)
                order.record["size"] = str(remaining)
                mark_pending(
                    order.record,
                    timestamp,
                    "PARTIALLY_CANCELLED",
                    cancelled_volume=str(cancelled),
                    reason="requested",
                )
            else:
                resting.remove(order)
                order.record.update(
                    status="cancelled", cancelled_at=timestamp.isoformat(), reason="requested"
                )
                mark_pending(order.record, timestamp, "CANCELLED", reason="requested")
        elif action.action_type == ActionType.CLOSE:
            if not any(p.id == action.position_id for p in open_positions) and any(
                row["position_id"] == str(action.position_id) and row["status"] == "CLOSED"
                for row in positions
            ):
                record["status"] = "cancelled_position_already_closed"
                return
            position = find_position(action.position_id)
            price = exit_quote(position, price)
            quantity = action.volume or position.volume
            if quantity > position.volume:
                raise ValueError("close rejected: requested volume exceeds open position volume")
            record.update(
                size=str(quantity),
                direction=-position.side,
                reason=action.metadata.get("reason", "algorithm"),
                order_type="MARKET",
            )
            close_position(position, quantity, price, timestamp, record["reason"])
            position = None
        elif action.action_type == ActionType.MODIFY:
            position = find_position(action.position_id)
            if (
                action.volume > 0
                or action.limit_price is not None
                or action.metadata.get("leverage") is not None
                or action.metadata.get("margin") is not None
            ):
                raise ValueError("an open position can only modify stop and take protection")
            position.stop_loss, position.take_profit = action.stop_loss, action.take_profit
            mark(position, timestamp, price, "MODIFIED")
            position = None
        elif action.action_type == ActionType.SPLIT:
            if position_mode != PositionMode.HEDGING:
                raise ValueError("split requires hedging mode")
            position = find_position(action.position_id)
            if action.volume >= position.volume:
                raise ValueError("split volume must be smaller than position volume")
            position.volume -= action.volume
            child = replace(position, id=uuid4(), volume=action.volume)
            open_positions.append(child)
            mark(position, timestamp, price, "SPLIT", child_id=str(child.id))
            mark(child, timestamp, price, "OPEN", parent_id=str(position.id))
            position = None
        elif action.action_type == ActionType.MERGE:
            if position_mode != PositionMode.HEDGING:
                raise ValueError("merge requires hedging mode")
            first = find_position(action.position_id)
            second = find_position(action.other_position_id)
            if first.side != second.side:
                quantity = min(first.volume, second.volume)
                close_position(first, quantity, price, timestamp, "merge")
                close_position(second, quantity, price, timestamp, "merge")
                position = (
                    first
                    if first in open_positions
                    else (second if second in open_positions else None)
                )
            else:
                total = first.volume + second.volume
                first.entry_price = (
                    first.entry_price * first.volume + second.entry_price * second.volume
                ) / total
                first.volume = total
                first.stop_loss, first.take_profit = second.stop_loss, second.take_profit
                mark(second, timestamp, price, "MERGED", into_id=str(first.id))
                open_positions.remove(second)
                mark(first, timestamp, price, "INCREASED", from_id=str(second.id))
                position = first
        else:
            raise ValueError("unsupported trading action")
        record["status"], record["filled_at"] = "filled", timestamp.isoformat()
        record["price"] = str(price)
        algorithm.on_order_filled(dict(record))
        if position is not None:
            bid = price - (
                rules.spread
                if action.action_type == ActionType.OPEN and action.side > 0
                else Decimal("0")
            )
            at_price(position, exit_quote(position, bid), timestamp)

    def fill_limit(
        order: _RestingOrder, price: Decimal, timestamp: datetime, bar: Optional[BarData] = None
    ) -> None:
        action = (
            execution_policy.prepare_fill(order.action, price)
            if execution_policy is not None
            else order.action
        )
        position = fill_open(action, price, timestamp, order.record)
        resting.remove(order)
        if order.record["status"] == "rejected_insufficient_margin":
            return
        order.record.update(status="filled", filled_at=timestamp.isoformat(), price=str(price))
        algorithm.on_order_filled(dict(order.record))
        if execution_policy is not None and execution_policy.cancel_pending_on_fill:
            cancel_resting(timestamp)
        bid = price - (rules.spread if action.side > 0 else Decimal("0"))
        if (
            position is not None
            and not at_price(position, exit_quote(position, bid), timestamp)
            and bar is not None
        ):
            bar_exit(position, bar, timestamp, intrabar_fill=True)

    algorithm.on_start(AlgorithmStartState(account.broker.id, pair, account, balance(), parameters))
    local_day = bars[0].timestamp.astimezone(tax_policy.timezone).date() + timedelta(days=1)
    timers = []
    while True:
        boundary = datetime.combine(local_day, time.min, tzinfo=tax_policy.timezone).astimezone(
            timezone.utc
        )
        if boundary > end:
            break
        timers.append(ScheduledEvent(boundary, "tax"))
        local_day += timedelta(days=1)

    key = (account.broker.id, pair.pair_code)

    def open_state(
        timestamp: datetime, price: Decimal, history: Sequence[BarData]
    ) -> AlgorithmState:
        current = BarData(
            pair.pair_code, bars[0].timeframe, timestamp, price, price, price, price, Decimal("0")
        )
        return AlgorithmState(
            timestamp,
            account.broker.id,
            pair,
            account,
            current,
            tuple(history),
            {},
            balance(),
            tuple(
                PositionSnapshot(
                    p.id,
                    account.id,
                    account.broker.id,
                    pair.pair_code,
                    binding_id,
                    p.volume * p.side,
                    p.entry_price,
                    exit_quote(p, price),
                    pnl(p, exit_quote(p, price)),
                    p.stop_loss,
                    p.take_profit,
                )
                for p in open_positions
            ),
            parameters,
        )

    def immediate(action: TradingAction, timestamp: datetime, price: Decimal) -> None:
        record = {
            "order_id": str(uuid4()),
            "action": action.action_type.value,
            "created_at": timestamp.isoformat(),
            "status": "pending",
            "position_id": (
                str(uuid4())
                if action.action_type == ActionType.OPEN
                else (str(action.position_id) if action.position_id else None)
            ),
            "size": str(action.volume),
            "direction": action.side,
        }
        orders.append(record)
        if action.action_type == ActionType.OPEN:
            mark_pending(record, timestamp, "PENDING")
        execute(action, record, price, timestamp)

    for moment in market_clock({key: bars}, timers):
        if moment.timestamp > end:
            break
        for event in moment.closes:
            for position in list(open_positions):
                bar_exit(position, event.bar, moment.timestamp)
            last_price = event.bar.close
            for order in list(resting):
                if order not in resting:
                    continue
                order.bars_waited += 1
                touched = (
                    event.bar.low + rules.spread <= order.action.limit_price
                    if order.action.side > 0
                    else event.bar.high >= order.action.limit_price
                )
                if touched:
                    assert order.action.limit_price is not None
                    fill_limit(order, order.action.limit_price, moment.timestamp, event.bar)
                elif (
                    order.action.expires_after_bars is not None
                    and order.bars_waited >= order.action.expires_after_bars
                ):
                    resting.remove(order)
                    order.record.update(
                        status="expired",
                        cancelled_at=moment.timestamp.isoformat(),
                        reason="expired",
                    )
                    mark_pending(order.record, moment.timestamp, "CANCELLED", reason="expired")
            completed = {
                name: aggregator.add(event.bar) for name, aggregator in aggregators.items()
            }
            current = completed["{}m".format(working_minutes)]
            if current is None or signal_bars is not None:
                continue
            snapshots = tuple(
                PositionSnapshot(
                    p.id,
                    account.id,
                    account.broker.id,
                    pair.pair_code,
                    binding_id,
                    p.volume * p.side,
                    p.entry_price,
                    last_price,
                    pnl(p, last_price),
                    p.stop_loss,
                    p.take_profit,
                )
                for p in open_positions
            )
            pending_snapshots = tuple(
                PendingOrderSnapshot(
                    o.id,
                    account.id,
                    account.broker.id,
                    pair.pair_code,
                    binding_id,
                    o.action.side,
                    o.action.volume,
                    o.action.limit_price,
                    o.action.stop_loss,
                    o.action.take_profit,
                    o.created_at,
                    o.bars_waited,
                    o.action.expires_after_bars,
                )
                for o in resting
                if o.action.limit_price is not None
            )
            state = AlgorithmState(
                timestamp=moment.timestamp,
                broker_id=account.broker.id,
                pair=pair,
                account=account,
                current_bar=current,
                history=tuple(aggregators["{}m".format(working_minutes)].completed),
                market_history={},
                balance=balance(),
                positions=snapshots,
                parameters=parameters,
                pending_orders=pending_snapshots,
                timeframes={
                    name: agg.completed[-1] for name, agg in aggregators.items() if agg.completed
                },
                partial_timeframes={
                    name: agg.partial
                    for name, agg in aggregators.items()
                    if agg.partial is not None
                },
            )
            for action in algorithm.on_bar(state):
                record = {
                    "order_id": str(uuid4()),
                    "action": action.action_type.value,
                    "created_at": moment.timestamp.isoformat(),
                    "status": "pending",
                    "position_id": (
                        str(uuid4())
                        if action.action_type == ActionType.OPEN
                        else str(action.position_id) if action.position_id else None
                    ),
                    "size": str(action.volume),
                    "direction": action.side,
                }
                if action.action_type == ActionType.OPEN:
                    record.update(
                        limit_price=(
                            str(action.limit_price) if action.limit_price is not None else None
                        ),
                        stop_loss=str(action.stop_loss) if action.stop_loss is not None else None,
                        take_profit=(
                            str(action.take_profit) if action.take_profit is not None else None
                        ),
                    )
                orders.append(record)
                if action.action_type == ActionType.OPEN:
                    mark_pending(record, moment.timestamp, "PENDING")
                queued.append((action, record))
        if moment.closes and last_price is not None:
            for position in open_positions:
                mark(position, moment.timestamp, exit_quote(position, last_price), "OPEN")
        for _ in moment.scheduled:
            apply_settlements(ledger.advance(moment.timestamp))
        if moment.timestamp < end:
            for event in moment.opens:
                last_price = event.price
                for position in list(open_positions):
                    at_price(position, exit_quote(position, event.price), moment.timestamp)
                history = (
                    signal_bars[: bisect_right(signal_starts, moment.timestamp) - 1]
                    if signal_bars is not None and bisect_right(signal_starts, moment.timestamp) > 0
                    else ()
                )
                state = open_state(moment.timestamp, event.price, history)
                for action in algorithm.on_market_open(state):
                    immediate(action, moment.timestamp, event.price)
                if signal_bars is not None:
                    cursor = bisect_right(signal_starts, moment.timestamp) - 1
                    if signal_cursor is not None and cursor > signal_cursor and history:
                        state = open_state(moment.timestamp, event.price, history)
                        state = replace(state, current_bar=history[-1])
                        for action in algorithm.on_bar(state):
                            immediate(action, moment.timestamp, event.price)
                    signal_cursor = cursor
                actions, queued = queued, []
                for action, record in actions:
                    execute(action, record, event.price, moment.timestamp)
                for order in list(resting):
                    if order not in resting:
                        continue
                    assert order.action.limit_price is not None
                    touched = (
                        event.price + rules.spread <= order.action.limit_price
                        if order.action.side > 0
                        else event.price >= order.action.limit_price
                    )
                    if touched:
                        fill_limit(
                            order,
                            event.price + (rules.spread if order.action.side > 0 else Decimal("0")),
                            moment.timestamp,
                        )
        record_balance(moment.timestamp)
    algorithm.on_end()

    def serialize_position(position: _Position) -> Dict[str, Any]:
        return {
            "id": str(position.id),
            "entry_price": position.entry_price,
            "opened_at": position.opened_at,
            "volume": str(position.volume),
            "side": position.side,
            "stop_loss": position.stop_loss,
            "take_profit": position.take_profit,
            "take_profit_order_type": "LIMIT" if rules.allows_limit_orders else "STOP",
        }

    serialized = [serialize_position(p) for p in open_positions]
    return {
        "payoff": str(balance().equity - account.initial_balance),
        "balance_history": balances,
        "trades": trades,
        "order_history": orders,
        "position_history": positions,
        "tax_settlements": settlements,
        "tax_pending": asdict(ledger.snapshot()),
        "open_position": serialized[0] if len(serialized) == 1 else None,
        "open_positions": serialized,
    }
