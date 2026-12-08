"""Causal single-market execution for the trusted one-bar momentum algorithm."""

from dataclasses import asdict, dataclass
from datetime import datetime, time, timedelta, timezone
from decimal import Decimal
from typing import Any, Dict, List, Optional, Sequence, Tuple
from uuid import uuid4

from backtest.core.market_clock import ScheduledEvent, market_clock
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
from backtest.strategies.one_bar_momentum import OneBarMomentumAlgorithm


@dataclass(frozen=True)
class LinearExecutionRules:
    tick_size: Decimal
    tick_value: Decimal
    margin_per_contract: Decimal
    round_trip_fee_per_contract: Decimal

    def __post_init__(self) -> None:
        for value in (self.tick_size, self.tick_value):
            if not value.is_finite() or value <= 0:
                raise ValueError("tick size and value must be positive and finite")
        for value in (self.margin_per_contract, self.round_trip_fee_per_contract):
            if not value.is_finite() or value < 0:
                raise ValueError("margin and fee must be nonnegative and finite")


def run_momentum(
    bars: Sequence[BarData],
    account: Account,
    pair: TradingPair,
    volume: Decimal,
    rules: LinearExecutionRules,
    tax_policy: TaxPolicy,
    end: datetime,
    allow_negative_balance: bool,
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

    algorithm = OneBarMomentumAlgorithm()
    binding_id = "one-bar-momentum"
    parameters = {"binding_id": binding_id, "volume": volume}
    cash = account.initial_balance
    last_price: Optional[Decimal] = None
    position: Optional[Dict[str, Any]] = None
    pending: Optional[TradingAction] = None
    trades: List[Dict[str, Any]] = []
    orders: List[Dict[str, Any]] = []
    balances: List[Dict[str, Any]] = []
    settlements: List[Dict[str, Any]] = []
    ledger = TaxLedger(tax_policy)

    def values() -> Tuple[Decimal, Decimal, Decimal]:
        margin = rules.margin_per_contract * volume if position else Decimal("0")
        pnl = (
            (last_price - position["entry_price"]) * volume * rules.tick_value / rules.tick_size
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
            last_price = event.bar.close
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
                        signed_volume=volume,
                        entry_price=position["entry_price"],
                        current_price=last_price,
                        unrealized_pnl=pnl,
                        stop_loss=None,
                        take_profit=None,
                    ),
                )
            # This runner admits only the one-bar algorithm, which needs no history.
            state = AlgorithmState(
                moment.timestamp,
                account.broker.id,
                pair,
                account,
                event.bar,
                (),
                {},
                balance(),
                snapshots,
                parameters,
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
                        "action": pending.action_type.value,
                        "created_at": moment.timestamp.isoformat(),
                        "status": "pending",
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
                if pending is None:
                    continue
                order = orders[-1]
                order["checked_at"] = moment.timestamp.isoformat()
                order["price"] = str(event.price)
                if pending.action_type == ActionType.OPEN:
                    if position or pending.side != 1 or pending.volume != volume:
                        raise RuntimeError("unsupported open action")
                    if pending.limit_price is not None or pending.stop_loss or pending.take_profit:
                        raise RuntimeError("only unprotected market orders are supported")
                    if (
                        not allow_negative_balance
                        and balance().available < rules.margin_per_contract * volume
                    ):
                        order["status"] = "rejected_insufficient_margin"
                    else:
                        position = {
                            "id": uuid4(),
                            "entry_price": event.price,
                            "opened_at": moment.timestamp,
                        }
                        order["status"] = "filled"
                elif pending.action_type == ActionType.CLOSE:
                    if (
                        not position
                        or pending.position_id != position["id"]
                        or pending.volume != volume
                    ):
                        raise RuntimeError("unsupported close action")
                    gross = (
                        (event.price - position["entry_price"])
                        * volume
                        * rules.tick_value
                        / rules.tick_size
                    )
                    fees = rules.round_trip_fee_per_contract * volume
                    net = gross - fees
                    cash += net
                    if ledger.record(moment.timestamp, net):
                        raise RuntimeError("tax settlement was not scheduled")
                    trades.append(
                        {
                            "position_id": str(position["id"]),
                            "opened_at": position["opened_at"].isoformat(),
                            "timestamp": moment.timestamp.isoformat(),
                            "pair_code": pair.pair_code,
                            "side": 1,
                            "volume": str(volume),
                            "entry_price": str(position["entry_price"]),
                            "exit_price": str(event.price),
                            "gross_pnl": str(gross),
                            "close_fees": str(fees),
                            "net_pnl": str(net),
                            "reason": "algorithm",
                        }
                    )
                    position = None
                    order["status"] = "filled"
                else:
                    raise RuntimeError("unsupported trading action")
                if order["status"] == "filled":
                    order["filled_at"] = moment.timestamp.isoformat()
                pending = None
        record_balance(moment.timestamp)
    algorithm.on_end()
    snapshot = ledger.snapshot()
    return {
        "payoff": str(balance().equity - account.initial_balance),
        "balance_history": balances,
        "trades": trades,
        "order_history": orders,
        "tax_settlements": settlements,
        "tax_pending": asdict(snapshot),
        "open_position": (
            {**position, "id": str(position["id"]), "volume": str(volume)} if position else None
        ),
    }
