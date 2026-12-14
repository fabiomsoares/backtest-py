"""Adapter from the strategy DSL to the simulation engine's typed actions."""

from decimal import Decimal, InvalidOperation
from typing import Iterable
from uuid import UUID

from backtest.models.simulation import (
    ActionType,
    Algorithm,
    AlgorithmState,
    OrderType,
    TradingAction,
)
from backtest.strategies.dsl import AlgorithmDSL, StrategyCommand


class DSLAlgorithm(Algorithm):
    """Run a validated DSL program as a simulation algorithm."""

    name = "user-dsl"

    def __init__(self, source: str) -> None:
        self.program = AlgorithmDSL(source)
        self.timeframe_references = self.program.timeframe_references

    def on_bar(self, state: AlgorithmState) -> Iterable[TradingAction]:
        commands = self.program.evaluate(state.current_bar, state)
        return tuple(self._to_action(command) for command in commands)

    @classmethod
    def _to_action(cls, command: StrategyCommand) -> TradingAction:
        args = dict(command.arguments)
        if command.name in ("createPosition", "createOrder"):
            side = cls._side(args["direction"])
            price = args.get("price")
            order_type = cls._order_type(args.get("limit")) if price is not None else None
            return TradingAction(
                ActionType.OPEN,
                volume=cls._decimal(args["size"], "size"),
                side=side,
                limit_price=cls._optional_decimal(price, "price"),
                order_type=order_type,
                stop_loss=cls._optional_decimal(args.get("stop"), "stop"),
                take_profit=cls._optional_decimal(args.get("take"), "take"),
                metadata={
                    "leverage": args.get("leverage"),
                    "margin": args.get("margin"),
                    "trading_pair": args.get("tradingpair"),
                    "account": args.get("account"),
                },
            )
        if command.name in ("closePosition", "cancelPosition", "cancelOrder"):
            identifier = args.get("positionId", args.get("orderId"))
            return TradingAction(
                ActionType.CANCEL if command.name == "cancelOrder" else ActionType.CLOSE,
                volume=cls._decimal(args["size"], "size"),
                position_id=(
                    cls._uuid(identifier, "positionId")
                    if command.name in ("closePosition", "cancelPosition")
                    else None
                ),
                order_id=(
                    cls._uuid(identifier, "orderId") if command.name == "cancelOrder" else None
                ),
            )
        if command.name == "splitPosition":
            unsupported = set(args) - {"positionId", "size"}
            if unsupported:
                raise ValueError("splitPosition accepts only positionId and size")
            return TradingAction(
                ActionType.SPLIT,
                volume=cls._decimal(args["size"], "size"),
                position_id=cls._uuid(args["positionId"], "positionId"),
            )
        if command.name == "mergePositions":
            return TradingAction(
                ActionType.MERGE,
                position_id=cls._uuid(args["positionId"], "positionId"),
                other_position_id=cls._uuid(args["otherPositionId"], "otherPositionId"),
            )
        if command.name == "modifyPosition":
            price = args.get("price")
            return TradingAction(
                ActionType.MODIFY,
                volume=(
                    cls._decimal(args["size"], "size")
                    if args.get("size") is not None
                    else Decimal("0")
                ),
                position_id=cls._uuid(args["positionId"], "positionId"),
                limit_price=cls._optional_decimal(price, "price"),
                order_type=cls._order_type(args.get("limit")) if price is not None else None,
                stop_loss=cls._optional_decimal(args.get("stop"), "stop"),
                take_profit=cls._optional_decimal(args.get("take"), "take"),
                metadata={
                    "leverage": args.get("leverage"),
                    "margin": args.get("margin"),
                },
            )
        raise ValueError("{} is not supported by the current engine".format(command.name))

    @staticmethod
    def _order_type(value: object) -> OrderType:
        try:
            result = value if isinstance(value, OrderType) else OrderType(str(value).upper())
        except ValueError as exc:
            raise ValueError(
                "limit must be LIMIT, STOP, or LIMITSTOP when price is provided"
            ) from exc
        if result == OrderType.MARKET:
            raise ValueError("market actions require price=None")
        return result

    @staticmethod
    def _side(value: object) -> int:
        if value in ("LONG", 1, Decimal("1")):
            return 1
        if value in ("SHORT", -1, Decimal("-1")):
            return -1
        raise ValueError("direction must be LONG or SHORT")

    @staticmethod
    def _decimal(value: object, name: str) -> Decimal:
        try:
            result = Decimal(str(value))
        except (InvalidOperation, ValueError, TypeError) as exc:
            raise ValueError("{} must be a decimal number".format(name)) from exc
        if not result.is_finite():
            raise ValueError("{} must be finite".format(name))
        return result

    @classmethod
    def _optional_decimal(cls, value: object, name: str):
        return None if value is None else cls._decimal(value, name)

    @staticmethod
    def _uuid(value: object, name: str) -> UUID:
        try:
            return value if isinstance(value, UUID) else UUID(str(value))
        except (ValueError, TypeError, AttributeError) as exc:
            raise ValueError("{} must be a valid position/order ID".format(name)) from exc
