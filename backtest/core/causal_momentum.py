"""Causal single-market execution for the trusted one-bar momentum algorithm."""

from dataclasses import asdict, dataclass
from datetime import datetime, time, timedelta, timezone
from decimal import Decimal
from typing import Any, Dict, List, Optional, Sequence, Tuple
from uuid import uuid4

from backtest.core.market_clock import ScheduledEvent, market_clock
from backtest.core.timeframes import TimeframeAggregator
from backtest.core.tax_ledger import DailyTaxSettlement, TaxLedger, TaxPolicy
from backtest.models.financial_entities import Account, TradingPair
from backtest.models.market_data import BarData
from backtest.models.simulation import (
    ActionType,
    AlgorithmStartState,
    AlgorithmState,
    BalanceSnapshot,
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

    def __post_init__(self) -> None:
        for value in (self.tick_size, self.tick_value):
            if not value.is_finite() or value <= 0:
                raise ValueError("tick size and value must be positive and finite")
        for value in (self.margin_per_contract, self.round_trip_fee_per_contract):
            if not value.is_finite() or value < 0:
                raise ValueError("margin and fee must be nonnegative and finite")
        if not isinstance(self.allows_limit_orders, bool):
            raise ValueError("allows_limit_orders must be a boolean")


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
) -> Dict[str, Any]:
    """Run one trusted strategy; ``end`` is an exclusive, aware period boundary.

    Market actions generated at a completed bar execute at the first available
    open at or after that completion. Unfilled actions and positions are retained.
    """
    if not bars:
        raise ValueError("the selected period contains no bars")
    if end.tzinfo is None or end.utcoffset() is None:
        raise ValueError("end must be timezone-aware")
    end = end.astimezone(timezone.utc)
    if not volume.is_finite() or volume <= 0:
        raise ValueError("volume must be positive and finite")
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

    algorithm = (
        DSLAlgorithm(algorithm_source)
        if algorithm_source is not None
        else OneBarMomentumAlgorithm()
    )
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
    binding_id = "one-bar-momentum"
    parameters = {"binding_id": binding_id, "volume": volume}
    cash = account.initial_balance
    last_price: Optional[Decimal] = None
    position: Optional[Dict[str, Any]] = None
    pending: Optional[TradingAction] = None
    trades: List[Dict[str, Any]] = []
    orders: List[Dict[str, Any]] = []
    positions: List[Dict[str, Any]] = []
    balances: List[Dict[str, Any]] = []
    history: List[BarData] = []
    settlements: List[Dict[str, Any]] = []
    ledger = TaxLedger(tax_policy)

    def values() -> Tuple[Decimal, Decimal, Decimal]:
        position_volume = position["volume"] if position else Decimal("0")
        direction = position["side"] if position else 1
        margin = rules.margin_per_contract * position_volume if position else Decimal("0")
        pnl = (
            (last_price - position["entry_price"])
            * position_volume
            * direction
            * rules.tick_value
            / rules.tick_size
            if position and last_price is not None
            else Decimal("0")
        )
        return margin, pnl, cash + pnl

    def balance() -> BalanceSnapshot:
        margin, pnl, equity = values()
        return BalanceSnapshot(account.id, cash, margin, equity - margin, pnl, equity)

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

    def close_position(price: Decimal, timestamp: datetime, reason: str) -> None:
        nonlocal cash, position
        if position is None:
            return
        closing_volume = position["volume"]
        gross = (
            (price - position["entry_price"])
            * closing_volume
            * position["side"]
            * rules.tick_value
            / rules.tick_size
        )
        fees = rules.round_trip_fee_per_contract * closing_volume
        net = gross - fees
        cash += net
        if ledger.record(timestamp, net):
            raise RuntimeError("tax settlement was not scheduled")
        trades.append(
            {
                "position_id": str(position["id"]),
                "opened_at": position["opened_at"].isoformat(),
                "timestamp": timestamp.isoformat(),
                "pair_code": pair.pair_code,
                "side": int(position["side"]),
                "volume": str(closing_volume),
                "entry_price": str(position["entry_price"]),
                "exit_price": str(price),
                "gross_pnl": str(gross),
                "close_fees": str(fees),
                "net_pnl": str(net),
                "reason": reason,
            }
        )
        positions.append(
            {
                "timestamp": timestamp.isoformat(),
                "position_id": str(position["id"]),
                "status": "CLOSED",
                "signed_volume": "0",
                "entry_price": str(position["entry_price"]),
                "current_price": str(price),
                "unrealized_pnl": "0",
                "realized_pnl": str(net),
                "stop_loss": None,
                "take_profit": None,
                "stop_order_type": None,
                "take_profit_order_type": None,
                "reason": reason,
            }
        )
        position = None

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
    for moment in market_clock({key: bars}, timers):
        if moment.timestamp > end:
            break
        for event in moment.closes:
            if position:
                is_long = position["side"] > 0
                stop = position["stop_loss"]
                take = position["take_profit"]
                exit_price = None
                exit_reason = ""
                if stop is not None and (
                    event.bar.low <= stop if is_long else event.bar.high >= stop
                ):
                    exit_price, exit_reason = stop, "stop_loss"
                elif take is not None and (
                    event.bar.high >= take if is_long else event.bar.low <= take
                ):
                    exit_price, exit_reason = take, "take_profit"
                if exit_price is not None:
                    close_position(exit_price, moment.timestamp, exit_reason)
            history.append(event.bar)
            completed = {key: aggregator.add(event.bar) for key, aggregator in aggregators.items()}
            last_price = event.bar.close
            current_working_bar = completed["{}m".format(working_minutes)]
            if current_working_bar is None:
                continue
            _, pnl, _ = values()
            snapshots = ()
            if position:
                snapshots = (
                    PositionSnapshot(
                        id=position["id"],
                        account_id=account.id,
                        broker_id=account.broker.id,
                        pair_code=pair.pair_code,
                        algorithm_id=binding_id,
                        signed_volume=position["volume"] * position["side"],
                        entry_price=position["entry_price"],
                        current_price=last_price,
                        unrealized_pnl=pnl,
                        stop_loss=position["stop_loss"],
                        take_profit=position["take_profit"],
                    ),
                )
            state = AlgorithmState(
                timestamp=moment.timestamp,
                broker_id=account.broker.id,
                pair=pair,
                account=account,
                current_bar=current_working_bar,
                history=tuple(aggregators["{}m".format(working_minutes)].completed),
                market_history={},
                balance=balance(),
                positions=snapshots,
                parameters=parameters,
                timeframes={
                    key: aggregator.completed[-1]
                    for key, aggregator in aggregators.items()
                    if aggregator.completed
                },
                partial_timeframes={
                    key: aggregator.partial
                    for key, aggregator in aggregators.items()
                    if aggregator.partial is not None
                },
            )
            actions = tuple(algorithm.on_bar(state))
            if pending is not None and actions:
                raise RuntimeError("algorithm generated an action while another is pending")
            if len(actions) > 1:
                raise RuntimeError("one-bar algorithm produced multiple actions")
            if actions:
                pending = actions[0]
                orders.append(
                    {
                        "order_id": str(uuid4()),
                        "action": pending.action_type.value,
                        "created_at": moment.timestamp.isoformat(),
                        "status": "pending",
                        "position_id": str(pending.position_id) if pending.position_id else None,
                        "size": str(pending.volume),
                        "direction": pending.side,
                    }
                )
        for _ in moment.scheduled:
            for settlement in ledger.advance(moment.timestamp):
                debit = (
                    settlement.withholding
                    if isinstance(settlement, DailyTaxSettlement)
                    else settlement.cash_due
                )
                cash -= debit
                settlements.append({"type": type(settlement).__name__, **asdict(settlement)})
        if moment.timestamp < end:
            for event in moment.opens:
                last_price = event.price
                if position:
                    is_long = position["side"] > 0
                    stop = position["stop_loss"]
                    take = position["take_profit"]
                    if stop is not None and (
                        event.price <= stop if is_long else event.price >= stop
                    ):
                        close_position(event.price, moment.timestamp, "stop_loss")
                    elif take is not None and (
                        event.price >= take if is_long else event.price <= take
                    ):
                        close_position(event.price, moment.timestamp, "take_profit")
                if pending is None:
                    continue
                order = orders[-1]
                order["checked_at"] = moment.timestamp.isoformat()
                order["price"] = str(event.price)
                if pending.action_type == ActionType.OPEN:
                    if position or pending.volume <= 0:
                        raise RuntimeError("unsupported open action")
                    if pending.limit_price is not None:
                        raise RuntimeError("limit orders are not supported by this runner")
                    if pending.stop_loss is not None and (
                        (event.price - pending.stop_loss) * pending.side <= 0
                    ):
                        raise ValueError("stop_loss must be on the losing side of entry")
                    if pending.take_profit is not None and (
                        (pending.take_profit - event.price) * pending.side <= 0
                    ):
                        raise ValueError("take_profit must be on the profitable side of entry")
                    if (
                        not allow_negative_balance
                        and balance().available < rules.margin_per_contract * pending.volume
                    ):
                        order["status"] = "rejected_insufficient_margin"
                    else:
                        position = {
                            "id": uuid4(),
                            "entry_price": event.price,
                            "opened_at": moment.timestamp,
                            "volume": pending.volume,
                            "side": pending.side,
                            "stop_loss": pending.stop_loss,
                            "take_profit": pending.take_profit,
                            "take_profit_order_type": (
                                "LIMIT" if rules.allows_limit_orders else "STOP"
                            ),
                        }
                        order["position_id"] = str(position["id"])
                        order["status"] = "filled"
                        positions.append(
                            {
                                "timestamp": moment.timestamp.isoformat(),
                                "position_id": str(position["id"]),
                                "status": "OPEN",
                                "signed_volume": str(position["volume"] * position["side"]),
                                "entry_price": str(position["entry_price"]),
                                "current_price": str(event.price),
                                "unrealized_pnl": "0",
                                "stop_loss": (
                                    str(position["stop_loss"])
                                    if position["stop_loss"] is not None
                                    else None
                                ),
                                "take_profit": (
                                    str(position["take_profit"])
                                    if position["take_profit"] is not None
                                    else None
                                ),
                                "stop_order_type": (
                                    "STOP" if position["stop_loss"] is not None else None
                                ),
                                "take_profit_order_type": (
                                    position["take_profit_order_type"]
                                    if position["take_profit"] is not None
                                    else None
                                ),
                            }
                        )
                elif pending.action_type == ActionType.CLOSE:
                    if not position:
                        order["status"] = "cancelled_position_already_closed"
                        pending = None
                        continue
                    if pending.position_id != position["id"]:
                        raise RuntimeError("unsupported close action")
                    closing_volume = pending.volume or position["volume"]
                    if closing_volume != position["volume"]:
                        raise RuntimeError("partial position closes are not supported")
                    close_position(event.price, moment.timestamp, "algorithm")
                    order["status"] = "filled"
                elif pending.action_type == ActionType.MODIFY:
                    if not position or pending.position_id != position["id"]:
                        raise RuntimeError("unsupported modify action")
                    if (
                        pending.volume > 0
                        or pending.limit_price is not None
                        or pending.metadata.get("leverage") is not None
                        or pending.metadata.get("margin") is not None
                    ):
                        raise ValueError(
                            "an open position can only modify stop and take protection"
                        )
                    position["stop_loss"] = pending.stop_loss
                    position["take_profit"] = pending.take_profit
                    position["take_profit_order_type"] = (
                        "LIMIT" if rules.allows_limit_orders else "STOP"
                    )
                    positions.append(
                        {
                            "timestamp": moment.timestamp.isoformat(),
                            "position_id": str(position["id"]),
                            "status": "MODIFIED",
                            "signed_volume": str(position["volume"] * position["side"]),
                            "entry_price": str(position["entry_price"]),
                            "current_price": str(event.price),
                            "unrealized_pnl": str(values()[1]),
                            "stop_loss": (
                                str(position["stop_loss"])
                                if position["stop_loss"] is not None
                                else None
                            ),
                            "take_profit": (
                                str(position["take_profit"])
                                if position["take_profit"] is not None
                                else None
                            ),
                            "stop_order_type": (
                                "STOP" if position["stop_loss"] is not None else None
                            ),
                            "take_profit_order_type": (
                                position["take_profit_order_type"]
                                if position["take_profit"] is not None
                                else None
                            ),
                        }
                    )
                    order["status"] = "filled"
                else:
                    raise RuntimeError("unsupported trading action")
                if order["status"] == "filled":
                    order["filled_at"] = moment.timestamp.isoformat()
                pending = None
        for event in moment.closes:
            if position:
                positions.append(
                    {
                        "timestamp": moment.timestamp.isoformat(),
                        "position_id": str(position["id"]),
                        "status": "OPEN",
                        "signed_volume": str(position["volume"] * position["side"]),
                        "entry_price": str(position["entry_price"]),
                        "current_price": str(last_price),
                        "unrealized_pnl": str(values()[1]),
                        "stop_loss": str(position["stop_loss"]) if position["stop_loss"] else None,
                        "take_profit": (
                            str(position["take_profit"]) if position["take_profit"] else None
                        ),
                        "stop_order_type": ("STOP" if position["stop_loss"] is not None else None),
                        "take_profit_order_type": (
                            position["take_profit_order_type"]
                            if position["take_profit"] is not None
                            else None
                        ),
                    }
                )
        record_balance(moment.timestamp)
    algorithm.on_end()
    snapshot = ledger.snapshot()
    return {
        "payoff": str(balance().equity - account.initial_balance),
        "balance_history": balances,
        "trades": trades,
        "order_history": orders,
        "position_history": positions,
        "tax_settlements": settlements,
        "tax_pending": asdict(snapshot),
        "open_position": (
            {
                **position,
                "id": str(position["id"]),
                "volume": str(position["volume"]),
                "side": int(position["side"]),
            }
            if position
            else None
        ),
    }
