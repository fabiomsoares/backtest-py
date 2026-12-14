"""Causal multi-market simulation engine."""

from dataclasses import dataclass, field, replace
from datetime import date, datetime, time, timedelta
from decimal import Decimal, getcontext
import hashlib
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple
from uuid import UUID, uuid4

from backtest.models.financial_entities import Account, TradingPair
from backtest.models.market_data import BarData
from backtest.models.simulation import (
    ActionType,
    AlgorithmBinding,
    AlgorithmStartState,
    AlgorithmState,
    BalanceSnapshot,
    PendingOrderSnapshot,
    OrderType,
    PositionMode,
    PositionSnapshot,
    SimulationContext,
    SimulationResult,
    SimulationRun,
    TradingAction,
)
from backtest.models.trading_rules import (
    Fee,
    FeeTiming,
    FeeType,
    TradingRules,
    OvernightTiming,
)

getcontext().prec = 28


@dataclass
class _Position:
    id: UUID
    account_id: UUID
    broker_id: UUID
    pair_code: str
    algorithm_id: str
    signed_volume: Decimal
    entry_price: Decimal
    open_fees: Decimal
    stop_loss: Optional[Decimal] = None
    take_profit: Optional[Decimal] = None
    opened_at: Optional[datetime] = None


@dataclass
class _AccountState:
    configuration: Any
    cash: Decimal
    positions: List[_Position] = field(default_factory=list)


@dataclass
class _PendingOrder:
    id: UUID
    binding: AlgorithmBinding
    action: TradingAction
    limit_price: Decimal
    created_at: datetime
    prepaid_fees: Decimal
    bars_waited: int = 0


class SimulationEngine:
    """Execute isolated runs without exposing future bars to algorithms."""

    def __init__(self, context: SimulationContext) -> None:
        self.context = context
        self._accounts: Dict[UUID, _AccountState] = {}
        self._rules: Dict[Tuple[UUID, str], TradingRules] = {}
        self._pairs: Dict[str, TradingPair] = {}
        self._histories: Dict[Tuple[UUID, str], List[BarData]] = {}
        self._balance_history: List[Dict[str, Any]] = []
        self._trades: List[Dict[str, Any]] = []
        self._stopped_early = False
        self._last_market_bar: Dict[Tuple[UUID, str], BarData] = {}
        self._pending_orders: List[_PendingOrder] = []
        self._order_history: List[Dict[str, Any]] = []
        self._position_history: List[Dict[str, Any]] = []

    def run(self, simulation_run: Optional[SimulationRun] = None) -> SimulationResult:
        """Execute a complete run and return its metrics and audit records."""
        if simulation_run is None:
            simulation_run = SimulationRun(
                context_id=self.context.id,
                bindings=tuple(self.context.bindings),
            )
        self._active_bindings = simulation_run.bindings
        self._reset()
        self._initialize_algorithms()

        events: List[Tuple[datetime, UUID, str, BarData]] = []
        for binding in simulation_run.bindings:
            key = self.context.binding_key(binding)
            bars = self.context.market_data.get(key)
            if not bars:
                raise ValueError(
                    "missing market data for broker {} and pair {}".format(
                        binding.broker_id, binding.pair_code
                    )
                )
            for bar in bars:
                events.append((bar.timestamp, binding.broker_id, binding.pair_code, bar))

        # De-duplicate data shared by multiple algorithms while retaining deterministic
        # account and binding action order.
        unique_events = sorted(
            {
                (timestamp, str(broker_id), pair_code): (timestamp, broker_id, pair_code, bar)
                for timestamp, broker_id, pair_code, bar in events
            }.values(),
            key=lambda item: (item[0], str(item[1]), item[2]),
        )

        current_timestamp: Optional[datetime] = None
        index = 0
        while index < len(unique_events):
            current_timestamp = unique_events[index][0]
            simultaneous: List[Tuple[datetime, UUID, str, BarData]] = []
            while index < len(unique_events) and unique_events[index][0] == current_timestamp:
                simultaneous.append(unique_events[index])
                index += 1

            # Publish every current bar before any algorithm acts, so all
            # strategies at a timestamp observe the same causal market state.
            for _, broker_id, pair_code, bar in simultaneous:
                self._apply_overnight_fees(broker_id, pair_code, bar)
                self._histories.setdefault((broker_id, pair_code), []).append(bar)
                self._process_exits(bar, broker_id, pair_code)
                self._process_pending_orders(bar, broker_id, pair_code)
                self._last_market_bar[(broker_id, pair_code)] = bar

            states = []
            simultaneous_by_key = {
                (broker_id, pair_code): bar for _, broker_id, pair_code, bar in simultaneous
            }
            for binding in simulation_run.bindings:
                bar = simultaneous_by_key.get((binding.broker_id, binding.pair_code))
                if bar is not None:
                    states.append(
                        (
                            binding,
                            bar,
                            tuple(binding.algorithm.on_bar(self._algorithm_state(binding, bar))),
                        )
                    )
            for binding, bar, actions in states:
                for action in actions:
                    self._apply_action(binding, action, bar, current_timestamp)
            self._record_balances(current_timestamp)
            self._mark_negative_balance(current_timestamp)
            if self._stopped_early:
                break

        if current_timestamp is not None:
            for order in list(self._pending_orders):
                self._cancel_order(order, current_timestamp, "end_of_run")
            self._close_all(current_timestamp)
            self._balance_history = [
                record
                for record in self._balance_history
                if record["timestamp"] != current_timestamp.isoformat()
            ]
            self._record_balances(current_timestamp)
        for binding in simulation_run.bindings:
            binding.algorithm.on_end()
        return self._build_result(simulation_run)

    def _reset(self) -> None:
        self._accounts = {
            configuration.account_id: _AccountState(
                configuration=configuration,
                cash=configuration.initial_balance,
            )
            for configuration in self.context.accounts
        }
        self._rules = {
            (rules.broker_id, rules.pair_code): rules for rules in self.context.trading_rules
        }
        self._pairs = {pair.pair_code: pair for pair in self.context.trading_pairs}
        self._histories = {}
        self._balance_history = []
        self._trades = []
        self._stopped_early = False
        self._last_market_bar = {}
        self._pending_orders = []
        self._order_history = []
        self._position_history = []

    def _initialize_algorithms(self) -> None:
        for binding in self._active_bindings:
            parameters: Dict[str, Any] = dict(binding.parameter_values)
            parameters["binding_id"] = binding.id
            state = AlgorithmStartState(
                broker_id=binding.broker_id,
                pair=self._require_pair(binding.pair_code),
                account=self._require_account(binding.account_id).configuration.account,
                balance=self._balance_snapshot(binding.account_id),
                parameters=parameters,
            )
            binding.algorithm.on_start(state)

    def _algorithm_state(self, binding: AlgorithmBinding, bar: BarData) -> AlgorithmState:
        account_state = self._require_account(binding.account_id)
        account = account_state.configuration.account
        pair = self._require_pair(binding.pair_code)
        balance = self._balance_snapshot(binding.account_id)
        positions = tuple(
            self._position_snapshot(
                position,
                (
                    self._last_price(position)
                    if (
                        position.broker_id,
                        position.pair_code,
                    )
                    != (binding.broker_id, binding.pair_code)
                    else bar.close
                ),
            )
            for position in account_state.positions
        )
        parameters: Dict[str, Any] = dict(binding.parameter_values)
        parameters["binding_id"] = binding.id
        return AlgorithmState(
            timestamp=bar.timestamp,
            broker_id=binding.broker_id,
            pair=pair,
            account=account,
            current_bar=bar,
            history=tuple(self._histories.get((binding.broker_id, binding.pair_code), [bar])),
            market_history={key: tuple(bars) for key, bars in self._histories.items()},
            balance=balance,
            positions=positions,
            parameters=parameters,
            pending_orders=tuple(
                PendingOrderSnapshot(
                    id=order.id,
                    account_id=order.binding.account_id,
                    broker_id=order.binding.broker_id,
                    pair_code=order.binding.pair_code,
                    algorithm_id=order.binding.id,
                    side=order.action.side,
                    volume=order.action.volume,
                    limit_price=order.limit_price,
                    stop_loss=order.action.stop_loss,
                    take_profit=order.action.take_profit,
                    created_at=order.created_at,
                    bars_waited=order.bars_waited,
                    expires_after_bars=order.action.expires_after_bars,
                )
                for order in self._pending_orders
                if order.binding.account_id == binding.account_id
            ),
        )

    def _apply_action(
        self,
        binding: AlgorithmBinding,
        action: TradingAction,
        bar: BarData,
        timestamp: datetime,
    ) -> None:
        if action.action_type == ActionType.OPEN:
            if action.limit_price is not None:
                order_type = action.order_type or OrderType.LIMIT
                if order_type != OrderType.LIMIT:
                    raise ValueError(
                        "{} orders are not supported by the simulation engine".format(
                            order_type.value
                        )
                    )
                rules = self._require_rules(binding.broker_id, binding.pair_code)
                if not rules.allows_limit_orders:
                    raise ValueError("limit orders are forbidden by trading rules")
                self._submit_limit_order(binding, action, timestamp)
            else:
                position = self._open_position(binding, action, bar, timestamp)
                if position is not None:
                    self._check_position_at_price(position, bar.close, timestamp)
        elif action.action_type == ActionType.CLOSE:
            self._close_position(binding, action, bar.close, timestamp)
        elif action.action_type == ActionType.MODIFY:
            self._modify_position(binding, action, bar)
        elif action.action_type == ActionType.SPLIT:
            self._split_position(binding, action, bar)
        elif action.action_type == ActionType.MERGE:
            self._merge_positions(binding, action, bar)
        elif action.action_type == ActionType.CANCEL:
            order = next(
                (
                    order
                    for order in self._pending_orders
                    if order.id == action.order_id
                    and order.binding.account_id == binding.account_id
                    and order.binding.broker_id == binding.broker_id
                    and order.binding.pair_code == binding.pair_code
                    and order.binding.id == binding.id
                ),
                None,
            )
            if order is None:
                raise ValueError("cancel rejected: no matching pending order")
            self._cancel_order(order, timestamp, "requested", action.volume)

    @staticmethod
    def _validate_protection(action: TradingAction, entry_price: Decimal) -> None:
        if action.stop_loss is not None and (entry_price - action.stop_loss) * action.side <= 0:
            raise ValueError("stop_loss must be on the losing side of entry")
        if action.take_profit is not None and (action.take_profit - entry_price) * action.side <= 0:
            raise ValueError("take_profit must be on the profitable side of entry")

    def _submit_limit_order(
        self, binding: AlgorithmBinding, action: TradingAction, timestamp: datetime
    ) -> None:
        price = action.limit_price
        if price is None:
            raise ValueError("a limit order requires limit_price")
        self._validate_protection(action, price)
        account = self._require_account(binding.account_id)
        rules = self._require_rules(binding.broker_id, binding.pair_code)
        pair = self._require_pair(binding.pair_code)
        valid, error = rules.validate_order(
            action.volume,
            price,
            Decimal("Infinity"),
            action.side > 0,
            pair.contract_size * pair.multiplying_factor,
        )
        if not valid:
            raise ValueError("limit order rejected: {}".format(error))
        fees = self._fees(rules, FeeTiming.ON_CREATE, action.volume, price, pair)
        if fees > self._available_balance(binding.account_id):
            raise ValueError("limit order rejected: insufficient funds for creation fee")
        account.cash -= fees
        order = _PendingOrder(
            id=uuid4(),
            binding=binding,
            action=action,
            limit_price=price,
            created_at=timestamp,
            prepaid_fees=fees,
        )
        self._pending_orders.append(order)
        self._record_order_event(order, timestamp, "PENDING", "submitted")

    def _record_order_event(
        self,
        order: _PendingOrder,
        timestamp: datetime,
        status: str,
        reason: str,
        fill_price: Optional[Decimal] = None,
    ) -> None:
        self._order_history.append(
            {
                "order_id": str(order.id),
                "timestamp": timestamp.isoformat(),
                "created_at": order.created_at.isoformat(),
                "account_id": str(order.binding.account_id),
                "broker_id": str(order.binding.broker_id),
                "pair_code": order.binding.pair_code,
                "algorithm_id": order.binding.id,
                "side": order.action.side,
                "volume": str(order.action.volume),
                "limit_price": str(order.limit_price),
                "stop_loss": (
                    str(order.action.stop_loss) if order.action.stop_loss is not None else None
                ),
                "take_profit": (
                    str(order.action.take_profit) if order.action.take_profit is not None else None
                ),
                "expires_after_bars": order.action.expires_after_bars,
                "bars_waited": order.bars_waited,
                "status": status,
                "reason": reason,
                "fill_price": str(fill_price) if fill_price is not None else None,
                "prepaid_fees": str(order.prepaid_fees),
            }
        )

    def _cancel_order(
        self,
        order: _PendingOrder,
        timestamp: datetime,
        reason: str,
        volume: Decimal = Decimal("0"),
    ) -> None:
        rules = self._require_rules(order.binding.broker_id, order.binding.pair_code)
        pair = self._require_pair(order.binding.pair_code)
        total = order.action.volume
        cancelled = volume or total
        if cancelled > total:
            raise ValueError("cancel rejected: requested volume exceeds pending order volume")
        remaining = total - cancelled
        if remaining and remaining < rules.min_volume:
            raise ValueError("cancel rejected: remaining volume below minimum")
        fees = self._fees(rules, FeeTiming.ON_CANCEL, cancelled, order.limit_price, pair)
        self._require_account(order.binding.account_id).cash -= fees
        cancelled_prepaid = order.prepaid_fees * cancelled / total
        if remaining:
            cancelled_order = replace(
                order,
                action=replace(order.action, volume=cancelled),
                prepaid_fees=cancelled_prepaid + fees,
            )
            order.action = replace(order.action, volume=remaining)
            order.prepaid_fees -= cancelled_prepaid
            self._record_order_event(cancelled_order, timestamp, "PARTIALLY_CANCELLED", reason)
        else:
            order.prepaid_fees += fees
            self._pending_orders.remove(order)
            self._record_order_event(order, timestamp, "CANCELLED", reason)

    def _process_pending_orders(self, bar: BarData, broker_id: UUID, pair_code: str) -> None:
        for order in list(self._pending_orders):
            if (order.binding.broker_id, order.binding.pair_code) != (broker_id, pair_code):
                continue
            order.bars_waited += 1
            touched = (
                bar.low <= order.limit_price
                if order.action.side > 0
                else bar.high >= order.limit_price
            )
            if touched:
                price = (
                    min(bar.open, order.limit_price)
                    if order.action.side > 0
                    else max(bar.open, order.limit_price)
                )
                account = self._require_account(order.binding.account_id)
                rules = self._require_rules(broker_id, pair_code)
                pair = self._require_pair(pair_code)
                valid, error = rules.validate_order(
                    order.action.volume,
                    price,
                    Decimal("Infinity"),
                    order.action.side > 0,
                    pair.contract_size * pair.multiplying_factor,
                )
                if not valid:
                    self._pending_orders.remove(order)
                    self._record_order_event(
                        order, bar.timestamp, "REJECTED", "trading_rules: {}".format(error)
                    )
                    continue
                fees = self._fees(rules, FeeTiming.ON_FILL, order.action.volume, price, pair)
                margin = self._resulting_margin(
                    account, order.binding, order.action, price, rules, pair
                )
                cash_after_fill = self._cash_after_fill(
                    account, order.binding, order.action, price, fees, order.prepaid_fees
                )
                if cash_after_fill < margin:
                    self._pending_orders.remove(order)
                    self._record_order_event(
                        order, bar.timestamp, "REJECTED", "insufficient_margin"
                    )
                    continue
                position = self._open_position(
                    order.binding,
                    order.action,
                    bar,
                    bar.timestamp,
                    execution_price=price,
                    prepaid_fees=order.prepaid_fees,
                )
                self._pending_orders.remove(order)
                self._record_order_event(order, bar.timestamp, "FILLED", "limit_touched", price)
                if position is not None and not self._check_position_at_price(
                    position, price, bar.timestamp
                ):
                    filled_at_open = (
                        bar.open <= order.limit_price
                        if order.action.side > 0
                        else bar.open >= order.limit_price
                    )
                    self._check_position_exit(
                        position,
                        bar,
                        allow_intrabar_tp=filled_at_open,
                        check_open_gap=filled_at_open,
                    )
                continue
            expiry = order.action.expires_after_bars
            if expiry is not None and order.bars_waited >= expiry:
                self._cancel_order(order, bar.timestamp, "expired")

    def _open_position(
        self,
        binding: AlgorithmBinding,
        action: TradingAction,
        bar: BarData,
        timestamp: datetime,
        execution_price: Optional[Decimal] = None,
        prepaid_fees: Optional[Decimal] = None,
    ) -> Optional[_Position]:
        price = execution_price if execution_price is not None else bar.close
        account_state = self._require_account(binding.account_id)
        existing_for_protection = next(
            (
                position
                for position in account_state.positions
                if account_state.configuration.position_mode == PositionMode.NETTING
                and position.broker_id == binding.broker_id
                and position.pair_code == binding.pair_code
            ),
            None,
        )
        if prepaid_fees is None and (
            existing_for_protection is None
            or (
                existing_for_protection.signed_volume * action.side < 0
                and action.volume > abs(existing_for_protection.signed_volume)
            )
        ):
            self._validate_protection(action, price)
        rules = self._require_rules(binding.broker_id, binding.pair_code)
        pair = self._require_pair(binding.pair_code)
        valid, error = rules.validate_order(
            action.volume,
            price,
            Decimal("Infinity"),
            action.side > 0,
            pair.contract_size * pair.multiplying_factor,
        )
        if not valid:
            raise ValueError("order rejected: {}".format(error))

        fees = self._fees(rules, FeeTiming.ON_FILL, action.volume, price, pair)
        if prepaid_fees is None:
            fees += self._fees(rules, FeeTiming.ON_CREATE, action.volume, price, pair)
        resulting_margin = self._resulting_margin(
            account_state, binding, action, price, rules, pair
        )
        projected_cash = self._cash_after_fill(
            account_state, binding, action, price, fees, prepaid_fees or Decimal("0")
        )
        if projected_cash - resulting_margin < 0:
            raise ValueError("order rejected: insufficient funds after margin and fill fees")
        account_state.cash -= fees
        entry_fees = fees + (prepaid_fees or Decimal("0"))
        signed_volume = action.volume * Decimal(action.side)
        mode = account_state.configuration.position_mode
        existing: Optional[_Position] = None
        if mode == PositionMode.NETTING:
            existing = next(
                (
                    position
                    for position in account_state.positions
                    if position.pair_code == binding.pair_code
                    and position.broker_id == binding.broker_id
                ),
                None,
            )
        if existing is None:
            position = _Position(
                id=uuid4(),
                account_id=binding.account_id,
                broker_id=binding.broker_id,
                pair_code=binding.pair_code,
                algorithm_id="netting" if mode == PositionMode.NETTING else binding.id,
                signed_volume=signed_volume,
                entry_price=price,
                open_fees=entry_fees,
                stop_loss=action.stop_loss,
                take_profit=action.take_profit,
                opened_at=timestamp,
            )
            account_state.positions.append(position)
            self._record_position(position, timestamp, price, "OPEN")
            return position

        before = existing.signed_volume
        after = before + signed_volume
        if before * signed_volume < 0:
            closed = min(abs(before), abs(signed_volume))
            closing_execution_fees = entry_fees * closed / action.volume
            self._realize_close(
                existing,
                closed,
                price,
                timestamp,
                execution_fees=closing_execution_fees,
            )
            remaining = abs(signed_volume) - closed
            if remaining > 0:
                position = _Position(
                    id=uuid4(),
                    account_id=binding.account_id,
                    broker_id=binding.broker_id,
                    pair_code=binding.pair_code,
                    algorithm_id="netting",
                    signed_volume=remaining * (Decimal(1) if signed_volume > 0 else Decimal(-1)),
                    entry_price=price,
                    open_fees=entry_fees * remaining / action.volume,
                    stop_loss=action.stop_loss,
                    take_profit=action.take_profit,
                    opened_at=timestamp,
                )
                account_state.positions.append(position)
                self._record_position(position, timestamp, price, "OPEN")
                return position
            return existing if after != 0 else None
        else:
            total = abs(before) + abs(signed_volume)
            existing.entry_price = (
                abs(before) * existing.entry_price + abs(signed_volume) * price
            ) / total
            existing.signed_volume = after
            existing.open_fees += entry_fees
            existing.stop_loss = action.stop_loss
            existing.take_profit = action.take_profit
            self._record_position(existing, timestamp, price, "INCREASED")
        return existing

    def _close_position(
        self,
        binding: AlgorithmBinding,
        action: TradingAction,
        price: Decimal,
        timestamp: datetime,
    ) -> None:
        account_state = self._require_account(binding.account_id)
        candidates = [
            position
            for position in account_state.positions
            if position.broker_id == binding.broker_id and position.pair_code == binding.pair_code
        ]
        if action.position_id is not None:
            candidates = [p for p in candidates if p.id == action.position_id]
        elif account_state.configuration.position_mode == PositionMode.HEDGING:
            candidates = [p for p in candidates if p.algorithm_id == binding.id]
        if not candidates:
            raise ValueError("close rejected: no matching open position")
        if action.volume > sum(abs(p.signed_volume) for p in candidates):
            raise ValueError("close rejected: requested volume exceeds open position volume")

        remaining = action.volume
        for position in list(candidates):
            available = abs(position.signed_volume)
            quantity = available if action.volume == 0 else min(available, remaining)
            self._realize_close(position, quantity, price, timestamp)
            if action.volume != 0:
                remaining -= quantity
                if remaining <= 0:
                    break

    def _matching_position(self, binding: AlgorithmBinding, position_id: UUID) -> _Position:
        account = self._require_account(binding.account_id)
        position = next(
            (
                p
                for p in account.positions
                if p.id == position_id
                and p.broker_id == binding.broker_id
                and p.pair_code == binding.pair_code
            ),
            None,
        )
        if position is None:
            raise ValueError("position not found for account, broker and pair")
        return position

    def _split_position(
        self, binding: AlgorithmBinding, action: TradingAction, bar: BarData
    ) -> None:
        account = self._require_account(binding.account_id)
        if account.configuration.position_mode != PositionMode.HEDGING:
            raise ValueError("split requires hedging mode")
        assert action.position_id is not None
        position = self._matching_position(binding, action.position_id)
        total = abs(position.signed_volume)
        remainder = total - action.volume
        minimum = self._require_rules(binding.broker_id, binding.pair_code).min_volume
        if action.volume < minimum or remainder < minimum:
            raise ValueError("split volumes must both meet the minimum volume")
        direction = Decimal(1) if position.signed_volume > 0 else Decimal(-1)
        fees = position.open_fees * action.volume / total
        child = replace(
            position, id=uuid4(), signed_volume=direction * action.volume, open_fees=fees
        )
        position.signed_volume = direction * remainder
        position.open_fees -= fees
        account.positions.append(child)
        self._record_position(position, bar.timestamp, bar.close, "SPLIT", child_id=str(child.id))
        self._record_position(child, bar.timestamp, bar.close, "OPEN", parent_id=str(position.id))

    def _merge_positions(
        self, binding: AlgorithmBinding, action: TradingAction, bar: BarData
    ) -> None:
        account = self._require_account(binding.account_id)
        if account.configuration.position_mode != PositionMode.HEDGING:
            raise ValueError("merge requires hedging mode")
        assert action.position_id is not None and action.other_position_id is not None
        first = self._matching_position(binding, action.position_id)
        second = self._matching_position(binding, action.other_position_id)
        if first.signed_volume * second.signed_volume < 0:
            quantity = min(abs(first.signed_volume), abs(second.signed_volume))
            self._realize_close(first, quantity, bar.close, bar.timestamp, reason="merge")
            self._realize_close(second, quantity, bar.close, bar.timestamp, reason="merge")
            survivor = (
                first
                if first in account.positions
                else (second if second in account.positions else None)
            )
            if survivor is not None:
                self._check_position_at_price(survivor, bar.close, bar.timestamp)
            return
        total = abs(first.signed_volume) + abs(second.signed_volume)
        first.entry_price = (
            abs(first.signed_volume) * first.entry_price
            + abs(second.signed_volume) * second.entry_price
        ) / total
        first.signed_volume += second.signed_volume
        first.open_fees += second.open_fees
        first.stop_loss = second.stop_loss
        first.take_profit = second.take_profit
        self._record_position(second, bar.timestamp, bar.close, "MERGED", into_id=str(first.id))
        account.positions.remove(second)
        self._record_position(first, bar.timestamp, bar.close, "INCREASED", from_id=str(second.id))
        self._check_position_at_price(first, bar.close, bar.timestamp)

    def _check_position_at_price(
        self, position: _Position, price: Decimal, timestamp: datetime
    ) -> bool:
        is_long = position.signed_volume > 0
        stop, take = position.stop_loss, position.take_profit
        reason = None
        if stop is not None and (price <= stop if is_long else price >= stop):
            reason = "stop_loss"
        elif take is not None and (price >= take if is_long else price <= take):
            reason = "take_profit"
        if reason is None:
            return False
        self._realize_close(position, abs(position.signed_volume), price, timestamp, reason=reason)
        return True

    def _modify_position(
        self, binding: AlgorithmBinding, action: TradingAction, bar: BarData
    ) -> None:
        account_state = self._require_account(binding.account_id)
        position = next(
            (
                item
                for item in account_state.positions
                if item.id == action.position_id
                and item.account_id == binding.account_id
                and item.broker_id == binding.broker_id
                and item.pair_code == binding.pair_code
            ),
            None,
        )
        if position is None:
            raise ValueError("modify rejected: position not found")
        position.stop_loss = action.stop_loss
        position.take_profit = action.take_profit
        self._record_position(position, bar.timestamp, bar.close, "MODIFIED")

    def _process_exits(self, bar: BarData, broker_id: UUID, pair_code: str) -> None:
        for account_state in self._accounts.values():
            for position in list(account_state.positions):
                if position.broker_id != broker_id or position.pair_code != pair_code:
                    continue
                self._check_position_exit(position, bar)

    def _check_position_exit(
        self,
        position: _Position,
        bar: BarData,
        allow_intrabar_tp: bool = True,
        check_open_gap: bool = True,
    ) -> None:
        is_long = position.signed_volume > 0
        stop = position.stop_loss
        target = position.take_profit
        exit_price: Optional[Decimal] = None
        reason = ""
        if check_open_gap:
            if stop is not None and (bar.open <= stop if is_long else bar.open >= stop):
                exit_price, reason = bar.open, "stop_loss"
            elif target is not None and (bar.open >= target if is_long else bar.open <= target):
                exit_price, reason = bar.open, "take_profit"
        # When both levels are touched and the open did not settle the order
        # of execution, assume the adverse level was reached first.
        if exit_price is None and stop is not None:
            if bar.low <= stop if is_long else bar.high >= stop:
                exit_price, reason = stop, "stop_loss"
        if exit_price is None and target is not None:
            favorable_price = (bar.high if is_long else bar.low) if allow_intrabar_tp else bar.close
            if favorable_price >= target if is_long else favorable_price <= target:
                exit_price, reason = target, "take_profit"
        if exit_price is not None:
            self._realize_close(
                position,
                abs(position.signed_volume),
                exit_price,
                bar.timestamp,
                reason=reason,
            )

    def _apply_overnight_fees(self, broker_id: UUID, pair_code: str, bar: BarData) -> None:
        previous = self._last_market_bar.get((broker_id, pair_code))
        if previous is None:
            return
        rules = self._require_rules(broker_id, pair_code)
        pair = self._require_pair(pair_code)
        charges = self._overnight_boundaries(rules, previous.timestamp, bar.timestamp)
        if charges == 0:
            return
        for account_state in self._accounts.values():
            for position in account_state.positions:
                if position.broker_id != broker_id or position.pair_code != pair_code:
                    continue
                fee = self._fees(
                    rules,
                    FeeTiming.ON_OVERNIGHT_FILLED,
                    abs(position.signed_volume),
                    previous.close,
                    pair,
                ) * Decimal(charges)
                account_state.cash -= fee
                position.open_fees += fee
        for order in self._pending_orders:
            if (order.binding.broker_id, order.binding.pair_code) == (broker_id, pair_code):
                fee = self._fees(
                    rules,
                    FeeTiming.ON_OVERNIGHT_PENDING,
                    order.action.volume,
                    previous.close,
                    pair,
                ) * Decimal(charges)
                self._require_account(order.binding.account_id).cash -= fee
                order.prepaid_fees += fee

    @staticmethod
    def _overnight_boundaries(rules: TradingRules, previous: datetime, current: datetime) -> int:
        if rules.overnight_timing == OvernightTiming.ON_PERIOD_CHANGE:
            return max((current.date() - previous.date()).days, 0)
        charge_time = rules.overnight_charge_time
        if charge_time is None:
            return 0
        first_date = previous.date()
        last_date = current.date()
        boundaries = 0
        day = first_date
        while day <= last_date:
            boundary = datetime.combine(day, charge_time)
            if previous < boundary <= current:
                boundaries += 1
            day += timedelta(days=1)
        return boundaries

    def _realize_close(
        self,
        position: _Position,
        volume: Decimal,
        close_price: Decimal,
        timestamp: datetime,
        reason: str = "signal",
        execution_fees: Decimal = Decimal("0"),
    ) -> None:
        account_state = self._require_account(position.account_id)
        rules = self._require_rules(position.broker_id, position.pair_code)
        pair = self._require_pair(position.pair_code)
        total_volume = abs(position.signed_volume)
        volume = min(volume, total_volume)
        direction = Decimal(1) if position.signed_volume > 0 else Decimal(-1)
        multiplier = pair.contract_size * pair.multiplying_factor
        gross_pnl = (close_price - position.entry_price) * volume * direction * multiplier
        allocated_open_fees = (
            position.open_fees * volume / total_volume if total_volume > 0 else Decimal("0")
        )
        close_fees = self._fees(rules, FeeTiming.ON_CLOSE, volume, close_price, pair)
        taxable_profit = gross_pnl - allocated_open_fees - execution_fees - close_fees
        tax = (
            taxable_profit * account_state.configuration.account.tax_regime.withholding_tax_rate
            if taxable_profit > 0
            else Decimal("0")
        )
        net_pnl = gross_pnl - allocated_open_fees - execution_fees - close_fees - tax
        # Open fees were debited at entry, so only close-side amounts affect
        # cash here. ``net_pnl`` includes the allocated entry fee for reporting.
        account_state.cash += gross_pnl - close_fees - tax
        self._trades.append(
            {
                "timestamp": timestamp.isoformat(),
                "account_id": str(position.account_id),
                "broker_id": str(position.broker_id),
                "pair_code": position.pair_code,
                "algorithm_id": position.algorithm_id,
                "position_id": str(position.id),
                "opened_at": position.opened_at.isoformat() if position.opened_at else None,
                "volume": str(volume),
                "side": int(direction),
                "entry_price": str(position.entry_price),
                "exit_price": str(close_price),
                "gross_pnl": str(gross_pnl),
                "open_fees": str(allocated_open_fees),
                "execution_fees": str(execution_fees),
                "close_fees": str(close_fees),
                "withholding_tax": str(tax),
                "net_pnl": str(net_pnl),
                "reason": reason,
            }
        )

        self._record_position(
            position,
            timestamp,
            close_price,
            "CLOSED" if volume >= total_volume else "PARTIALLY_CLOSED",
            closed_volume=str(volume),
            remaining_volume=str(total_volume - volume),
            gross_pnl=str(gross_pnl),
            net_pnl=str(net_pnl),
            reason=reason,
        )
        if volume >= total_volume:
            account_state.positions.remove(position)
        else:
            position.signed_volume -= direction * volume
            position.open_fees -= allocated_open_fees

    def _fees(
        self,
        rules: TradingRules,
        timing: FeeTiming,
        volume: Decimal,
        price: Decimal,
        pair: TradingPair,
    ) -> Decimal:
        multiplier = pair.contract_size * pair.multiplying_factor
        notional = volume * price * multiplier
        margin = rules.calculate_margin_required(volume, price, multiplier)
        return sum(
            self._fee_amount(fee, volume, notional, margin)
            for fee in (rules.brokerage_fee, rules.custody_fee, rules.leverage_fee)
            if fee is not None and fee.fee_timing == timing
        )

    @staticmethod
    def _fee_amount(fee: Fee, volume: Decimal, notional: Decimal, margin: Decimal) -> Decimal:
        if fee.fee_type == FeeType.NO_FEE:
            return Decimal("0")
        if fee.fee_type == FeeType.FLAT_PER_VOLUME:
            return fee.amount * volume
        if fee.fee_type == FeeType.FLAT_PER_TRADE:
            return fee.amount
        if fee.fee_type == FeeType.PERCENT_OF_NOTIONAL:
            return fee.amount * notional
        if fee.fee_type == FeeType.PERCENT_OF_MARGIN:
            return fee.amount * margin
        return Decimal("0")

    def _close_all(self, timestamp: datetime) -> None:
        for account_state in self._accounts.values():
            for position in list(account_state.positions):
                bars = self._histories.get((position.broker_id, position.pair_code), [])
                if bars:
                    self._realize_close(
                        position,
                        abs(position.signed_volume),
                        bars[-1].close,
                        timestamp,
                        reason="end_of_run",
                    )

    def _record_balances(self, timestamp: datetime) -> None:
        for account_id in self._accounts:
            snapshot = self._balance_snapshot(account_id)
            self._balance_history.append(
                {
                    "timestamp": timestamp.isoformat(),
                    "account_id": str(account_id),
                    "cash": str(snapshot.cash),
                    "margin_reserved": str(snapshot.margin_reserved),
                    "available": str(snapshot.available),
                    "unrealized_pnl": str(snapshot.unrealized_pnl),
                    "equity": str(snapshot.equity),
                }
            )
            for position in self._accounts[account_id].positions:
                self._record_position(
                    position, timestamp, self._last_price(position), "MARK_TO_MARKET"
                )

    def _record_position(
        self,
        position: _Position,
        timestamp: datetime,
        price: Decimal,
        status: str,
        **details: Any,
    ) -> None:
        snapshot = self._position_snapshot(position, price)
        self._position_history.append(
            {
                "timestamp": timestamp.isoformat(),
                "opened_at": position.opened_at.isoformat() if position.opened_at else None,
                "position_id": str(position.id),
                "account_id": str(position.account_id),
                "broker_id": str(position.broker_id),
                "pair_code": position.pair_code,
                "algorithm_id": position.algorithm_id,
                "status": status,
                "signed_volume": str(position.signed_volume),
                "entry_price": str(position.entry_price),
                "current_price": str(price),
                "unrealized_pnl": str(snapshot.unrealized_pnl),
                "stop_loss": str(position.stop_loss) if position.stop_loss is not None else None,
                "take_profit": (
                    str(position.take_profit) if position.take_profit is not None else None
                ),
                **details,
            }
        )

    def _balance_snapshot(self, account_id: UUID) -> BalanceSnapshot:
        account_state = self._require_account(account_id)
        unrealized = Decimal("0")
        margin = Decimal("0")
        for position in account_state.positions:
            history = self._histories.get((position.broker_id, position.pair_code), [])
            if not history:
                continue
            pair = self._require_pair(position.pair_code)
            rules = self._require_rules(position.broker_id, position.pair_code)
            price = history[-1].close
            direction = Decimal(1) if position.signed_volume > 0 else Decimal(-1)
            multiplier = pair.contract_size * pair.multiplying_factor
            unrealized += (price - position.entry_price) * position.signed_volume * multiplier
            margin += rules.calculate_margin_required(
                abs(position.signed_volume), price, multiplier
            )
        available = account_state.cash - margin
        return BalanceSnapshot(
            account_id=account_id,
            cash=account_state.cash,
            margin_reserved=margin,
            available=available,
            unrealized_pnl=unrealized,
            equity=account_state.cash + unrealized,
        )

    def _position_snapshot(self, position: _Position, current_price: Decimal) -> PositionSnapshot:
        pair = self._require_pair(position.pair_code)
        unrealized = (
            (current_price - position.entry_price)
            * position.signed_volume
            * pair.contract_size
            * pair.multiplying_factor
        )
        return PositionSnapshot(
            id=position.id,
            account_id=position.account_id,
            broker_id=position.broker_id,
            pair_code=position.pair_code,
            algorithm_id=position.algorithm_id,
            signed_volume=position.signed_volume,
            entry_price=position.entry_price,
            current_price=current_price,
            unrealized_pnl=unrealized,
            stop_loss=position.stop_loss,
            take_profit=position.take_profit,
        )

    def _available_balance(self, account_id: UUID) -> Decimal:
        return self._balance_snapshot(account_id).available

    def _resulting_margin(
        self,
        account_state: _AccountState,
        binding: AlgorithmBinding,
        action: TradingAction,
        price: Decimal,
        rules: TradingRules,
        pair: TradingPair,
    ) -> Decimal:
        multiplier = pair.contract_size * pair.multiplying_factor
        signed_volume = action.volume * Decimal(action.side)
        total = Decimal("0")
        found = False
        for position in account_state.positions:
            position_pair = self._require_pair(position.pair_code)
            position_rules = self._require_rules(position.broker_id, position.pair_code)
            quantity = abs(position.signed_volume)
            if (
                account_state.configuration.position_mode == PositionMode.NETTING
                and position.broker_id == binding.broker_id
                and position.pair_code == binding.pair_code
            ):
                quantity = abs(position.signed_volume + signed_volume)
                found = True
            if quantity > 0:
                total += position_rules.calculate_margin_required(
                    quantity,
                    (
                        price
                        if position.broker_id == binding.broker_id
                        and position.pair_code == binding.pair_code
                        else self._last_price(position)
                    ),
                    (
                        multiplier
                        if position.broker_id == binding.broker_id
                        and position.pair_code == binding.pair_code
                        else position_pair.contract_size * position_pair.multiplying_factor
                    ),
                )
        if account_state.configuration.position_mode == PositionMode.HEDGING or not found:
            total += rules.calculate_margin_required(action.volume, price, multiplier)
        return total

    def _cash_after_fill(
        self,
        account_state: _AccountState,
        binding: AlgorithmBinding,
        action: TradingAction,
        price: Decimal,
        fees: Decimal,
        prepaid_fees: Decimal,
    ) -> Decimal:
        cash = account_state.cash - fees
        if account_state.configuration.position_mode != PositionMode.NETTING:
            return cash
        existing = next(
            (
                p
                for p in account_state.positions
                if p.broker_id == binding.broker_id and p.pair_code == binding.pair_code
            ),
            None,
        )
        if existing is None or existing.signed_volume * action.side >= 0:
            return cash
        quantity = min(abs(existing.signed_volume), action.volume)
        pair = self._require_pair(binding.pair_code)
        rules = self._require_rules(binding.broker_id, binding.pair_code)
        direction = Decimal(1) if existing.signed_volume > 0 else Decimal(-1)
        gross = (
            (price - existing.entry_price)
            * quantity
            * direction
            * pair.contract_size
            * pair.multiplying_factor
        )
        open_fees = existing.open_fees * quantity / abs(existing.signed_volume)
        execution_fees = (fees + prepaid_fees) * quantity / action.volume
        close_fees = self._fees(rules, FeeTiming.ON_CLOSE, quantity, price, pair)
        taxable = gross - open_fees - execution_fees - close_fees
        tax = (
            max(taxable, Decimal("0"))
            * account_state.configuration.account.tax_regime.withholding_tax_rate
        )
        return cash + gross - close_fees - tax

    def _last_price(self, position: _Position) -> Decimal:
        bars = self._histories.get((position.broker_id, position.pair_code), [])
        return bars[-1].close if bars else position.entry_price

    def _mark_negative_balance(self, timestamp: datetime) -> None:
        if self.context.stop_on_negative_balance and any(
            self._balance_snapshot(account_id).equity < 0 for account_id in self._accounts
        ):
            self._stopped_early = True

    def _build_result(self, simulation_run: SimulationRun) -> SimulationResult:
        initial = sum(
            (configuration.initial_balance for configuration in self.context.accounts),
            Decimal("0"),
        )
        final = sum(
            (self._balance_snapshot(account_id).equity for account_id in self._accounts),
            Decimal("0"),
        )
        payoff = final - initial
        metrics = self._calculate_metrics(initial, final, payoff)
        if self.context.custom_metric is not None:
            metrics["custom"] = self.context.custom_metric(self._balance_history, self._trades)
        return SimulationResult(
            run=simulation_run,
            payoff=payoff,
            metrics=metrics,
            balance_history=tuple(self._balance_history),
            trades=tuple(self._trades),
            completed_at=datetime.now(),
            stopped_early=self._stopped_early,
            context_snapshot=self._context_snapshot(),
            order_history=tuple(self._order_history),
            position_history=tuple(self._position_history),
        )

    def _context_snapshot(self) -> Dict[str, Any]:
        accounts = []
        for configured in self.context.accounts:
            account = configured.account
            accounts.append(
                {
                    "id": str(account.id),
                    "agent": {
                        "id": str(account.agent.id),
                        "name": account.agent.name,
                    },
                    "broker": {
                        "id": str(account.broker.id),
                        "code": account.broker.code,
                        "name": account.broker.name,
                    },
                    "base_asset": account.base_asset.ticker,
                    "initial_balance": str(configured.initial_balance),
                    "position_mode": configured.position_mode.value,
                    "withholding_tax_rate": str(account.tax_regime.withholding_tax_rate),
                }
            )
        pairs = [
            {
                "id": str(pair.id),
                "pair_code": pair.pair_code,
                "base_asset": pair.base_asset.ticker,
                "quote_asset": pair.quote_asset.ticker,
                "multiplying_factor": str(pair.multiplying_factor),
                "contract_size": str(pair.contract_size),
            }
            for pair in self.context.trading_pairs
        ]
        rules = []
        for rule in self.context.trading_rules:
            fees = {}
            for name in ("brokerage_fee", "custody_fee", "leverage_fee"):
                fee = getattr(rule, name)
                fees[name] = (
                    None
                    if fee is None
                    else {
                        "type": fee.fee_type.value,
                        "timing": fee.fee_timing.value,
                        "amount": str(fee.amount),
                    }
                )
            rules.append(
                {
                    "id": str(rule.id),
                    "broker_id": str(rule.broker_id),
                    "pair_code": rule.pair_code,
                    "leverage_type": rule.leverage_type.value,
                    "leverage_value": str(rule.leverage_value),
                    "fees": fees,
                    "overnight_timing": rule.overnight_timing.value,
                    "overnight_charge_time": (
                        rule.overnight_charge_time.isoformat()
                        if rule.overnight_charge_time
                        else None
                    ),
                    "min_volume": str(rule.min_volume),
                    "min_notional_amount": str(rule.min_notional_amount),
                    "min_margin_amount": str(rule.min_margin_amount),
                    "allows_long": rule.allows_long,
                    "allows_short": rule.allows_short,
                }
            )
        series = []
        for (broker_id, pair_code), bars in sorted(
            self.context.market_data.items(),
            key=lambda item: (str(item[0][0]), item[0][1]),
        ):
            digest = hashlib.sha256()
            ordered = sorted(bars, key=lambda bar: bar.timestamp)
            for bar in ordered:
                digest.update(
                    "{}|{}|{}|{}|{}|{}\n".format(
                        bar.timestamp.isoformat(),
                        bar.open,
                        bar.high,
                        bar.low,
                        bar.close,
                        bar.volume,
                    ).encode("utf-8")
                )
            series.append(
                {
                    "broker_id": str(broker_id),
                    "pair_code": pair_code,
                    "bars": len(ordered),
                    "timeframes": [
                        {
                            "unit": timeframe.unit.value,
                            "multiplier": timeframe.multiplier,
                            "offset": timeframe.offset,
                            "code": timeframe.code,
                        }
                        for timeframe in sorted(
                            {bar.timeframe for bar in ordered},
                            key=lambda frame: (
                                frame.unit.value,
                                frame.multiplier,
                                frame.offset,
                                frame.code,
                            ),
                        )
                    ],
                    "start": ordered[0].timestamp.isoformat() if ordered else None,
                    "end": ordered[-1].timestamp.isoformat() if ordered else None,
                    "sha256": digest.hexdigest(),
                }
            )
        return {
            "id": str(self.context.id),
            "accounts": accounts,
            "trading_pairs": pairs,
            "trading_rules": rules,
            "market_data": series,
            "stop_on_negative_balance": self.context.stop_on_negative_balance,
            "periods_per_year": self.context.periods_per_year,
        }

    def _calculate_metrics(
        self, initial: Decimal, final: Decimal, payoff: Decimal
    ) -> Dict[str, Any]:
        values: Dict[datetime, Decimal] = {}
        for record in self._balance_history:
            timestamp = datetime.fromisoformat(str(record["timestamp"]))
            values[timestamp] = values.get(timestamp, Decimal("0")) + Decimal(str(record["equity"]))
        ordered = [(timestamp, value) for timestamp, value in sorted(values.items())]
        returns = [
            (current / previous - Decimal("1"))
            for (_, previous), (_, current) in zip(ordered, ordered[1:])
            if previous != 0
        ]
        if returns:
            mean = sum(returns) / Decimal(len(returns))
            variance = sum((value - mean) ** 2 for value in returns) / Decimal(
                max(len(returns) - 1, 1)
            )
            stddev = variance.sqrt()
            sharpe = (
                float(mean / stddev) * (self.context.periods_per_year**0.5) if stddev != 0 else 0.0
            )
        else:
            sharpe = 0.0
        peak = initial
        max_drawdown = Decimal("0")
        drawdown_start = initial
        for _, value in ordered:
            if value > peak:
                peak = value
            drawdown = max(peak - value, Decimal("0"))
            if drawdown > max_drawdown:
                max_drawdown = drawdown
                drawdown_start = peak
        max_drawdown_pct = (
            max_drawdown / drawdown_start * Decimal("100") if drawdown_start else Decimal("0")
        )
        wins = [
            Decimal(str(trade["net_pnl"]))
            for trade in self._trades
            if Decimal(str(trade["net_pnl"])) > 0
        ]
        losses = [
            Decimal(str(trade["net_pnl"]))
            for trade in self._trades
            if Decimal(str(trade["net_pnl"])) < 0
        ]
        r2 = self._r_squared(ordered)
        return {
            "initial_balance": str(initial),
            "final_balance": str(final),
            "payoff": str(payoff),
            "total_return": str(payoff / initial * Decimal("100") if initial else Decimal("0")),
            "sharpe_ratio": sharpe,
            "max_drawdown": str(max_drawdown),
            "max_drawdown_pct": str(max_drawdown_pct),
            "recovery_factor": str(payoff / max_drawdown if max_drawdown else Decimal("0")),
            "r_squared": r2,
            "trades": len(self._trades),
            "wins": len(wins),
            "losses": len(losses),
            "win_rate": len(wins) / len(self._trades) if self._trades else 0.0,
            "profit_factor": (str(sum(wins) / abs(sum(losses))) if losses else "0"),
            "limit_orders_submitted": sum(
                event["status"] == "PENDING" for event in self._order_history
            ),
            "limit_orders_filled": sum(
                event["status"] == "FILLED" for event in self._order_history
            ),
            "limit_orders_cancelled": sum(
                event["status"] == "CANCELLED" for event in self._order_history
            ),
            "limit_orders_rejected": sum(
                event["status"] == "REJECTED" for event in self._order_history
            ),
        }

    @staticmethod
    def _r_squared(points: List[Tuple[datetime, Decimal]]) -> float:
        if len(points) < 2:
            return 0.0
        values = [float(value) for _, value in points]
        xs = [float(index) for index in range(len(values))]
        mean_x = sum(xs) / len(xs)
        mean_y = sum(values) / len(values)
        denominator = sum((x - mean_x) ** 2 for x in xs)
        if denominator == 0:
            return 0.0
        slope = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, values)) / denominator
        intercept = mean_y - slope * mean_x
        residual = sum((y - (slope * x + intercept)) ** 2 for x, y in zip(xs, values))
        total = sum((y - mean_y) ** 2 for y in values)
        return 1.0 - residual / total if total else 1.0

    def _require_account(self, account_id: UUID) -> _AccountState:
        try:
            return self._accounts[account_id]
        except KeyError as exc:
            raise ValueError("account {} is not configured".format(account_id)) from exc

    def _require_rules(self, broker_id: UUID, pair_code: str) -> TradingRules:
        try:
            return self._rules[(broker_id, pair_code)]
        except KeyError as exc:
            raise ValueError(
                "missing trading rules for broker {} and pair {}".format(broker_id, pair_code)
            ) from exc

    def _require_pair(self, pair_code: str) -> TradingPair:
        try:
            return self._pairs[pair_code]
        except KeyError as exc:
            raise ValueError("trading pair {} is not configured".format(pair_code)) from exc
