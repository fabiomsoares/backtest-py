"""Restricted, deterministic strategy DSL."""

import ast
import operator
import re
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple

_ACTIONS = {
    "createPosition": {
        "account",
        "tradingpair",
        "size",
        "direction",
        "price",
        "limit",
        "leverage",
        "margin",
        "stop",
        "take",
    },
    "modifyPosition": {
        "positionId",
        "size",
        "price",
        "limit",
        "leverage",
        "margin",
        "stop",
        "take",
    },
    "splitPosition": {"positionId", "size", "price", "limit", "leverage", "margin", "stop", "take"},
    "mergePositions": {"positionId", "otherPositionId"},
    "closePosition": {"positionId", "size"},
    "cancelPosition": {"positionId", "size"},
    "createOrder": {"account", "tradingpair", "size", "direction", "price", "limit"},
    "modifyOrder": {"orderId", "size", "price", "limit"},
    "splitOrder": {"orderId", "size", "price", "limit"},
    "cancelOrder": {"orderId", "size"},
}
_REQUIRED = {
    "createPosition": {"size", "direction"},
    "modifyPosition": {"positionId"},
    "splitPosition": {"positionId", "size"},
    "mergePositions": {"positionId", "otherPositionId"},
    "closePosition": {"positionId", "size"},
    "cancelPosition": {"positionId", "size"},
    "createOrder": {"size", "direction"},
    "modifyOrder": {"orderId"},
    "splitOrder": {"orderId", "size"},
    "cancelOrder": {"orderId", "size"},
}
_BINARY = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.Mod: operator.mod,
}
_COMPARE = {
    ast.Eq: operator.eq,
    ast.NotEq: operator.ne,
    ast.Lt: operator.lt,
    ast.LtE: operator.le,
    ast.Gt: operator.gt,
    ast.GtE: operator.ge,
}
_BAR_FIELDS = {"symbol", "timeframe", "timestamp", "open", "high", "low", "close", "volume"}
_STATE_FIELDS = {
    "timestamp",
    "broker_id",
    "pair",
    "account",
    "current_bar",
    "history",
    "market_history",
    "balance",
    "positions",
    "pending_orders",
    "parameters",
    "timeframes",
    "partial_timeframes",
}
_POSITION_FIELDS = {
    "id",
    "account_id",
    "broker_id",
    "pair_code",
    "algorithm_id",
    "signed_volume",
    "entry_price",
    "current_price",
    "unrealized_pnl",
    "stop_loss",
    "take_profit",
}
_ORDER_FIELDS = {
    "id",
    "account_id",
    "broker_id",
    "pair_code",
    "algorithm_id",
    "side",
    "volume",
    "limit_price",
    "stop_loss",
    "take_profit",
    "created_at",
    "bars_waited",
    "expires_after_bars",
}
_SAFE_FIELDS = {
    "account": {"id", "initial_balance", "broker", "agent", "base_asset"},
    "pair": {"id", "pair_code", "base_asset", "quote_asset"},
    "broker": {"id", "code", "name"},
    "agent": {"id", "name"},
    "asset": {"ticker", "name", "asset_type"},
    "timeframe": {"unit", "multiplier", "offset", "code"},
    "unit": {"value"},
}


@dataclass(frozen=True)
class StrategyCommand:
    name: str
    arguments: Mapping[str, Any]


class DSLValidationError(ValueError):
    """Raised when source is outside the supported DSL."""


class AlgorithmDSL:
    """Parse and safely interpret the supported ``on_bar`` language subset."""

    def __init__(self, source: str) -> None:
        if not isinstance(source, str) or not source.strip() or len(source) > 32_000:
            raise DSLValidationError("source must contain 1 to 32000 characters")
        try:
            tree = ast.parse(source, mode="exec")
        except SyntaxError as exc:
            raise DSLValidationError("line {}: {}".format(exc.lineno or 1, exc.msg)) from exc
        if (
            len(tree.body) != 1
            or not isinstance(tree.body[0], ast.FunctionDef)
            or tree.body[0].name != "on_bar"
            or [arg.arg for arg in tree.body[0].args.args] != ["bar", "state"]
            or tree.body[0].args.defaults
            or tree.body[0].args.vararg
            or tree.body[0].args.kwarg
        ):
            raise DSLValidationError("define exactly: def on_bar(bar, state):")
        self._function = tree.body[0]
        self._validate_block(self._function.body)
        self.source = source

    @classmethod
    def validate(cls, source: str) -> Dict[str, Any]:
        program = cls(source)
        return {
            "valid": True,
            "entrypoint": "on_bar",
            "actions": sorted(program.action_names),
        }

    @property
    def action_names(self) -> set:
        return {
            node.func.id
            for node in ast.walk(self._function)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
        } & set(_ACTIONS)

    @property
    def timeframe_references(self) -> Dict[str, int]:
        references: Dict[str, int] = {}
        for node in ast.walk(self._function):
            if not isinstance(node, ast.Subscript) or not isinstance(node.value, ast.Attribute):
                continue
            owner = node.value.value
            if (
                not isinstance(owner, ast.Name)
                or owner.id != "state"
                or node.value.attr not in {"timeframes", "partial_timeframes"}
                or not isinstance(node.slice, ast.Constant)
                or not isinstance(node.slice.value, str)
            ):
                continue
            match = re.fullmatch(r"([1-9][0-9]*)m", node.slice.value)
            if match:
                references[node.slice.value] = int(match.group(1))
        return references

    def evaluate(self, bar: Any, state: Any) -> Tuple[StrategyCommand, ...]:
        commands: List[StrategyCommand] = []
        scope: Dict[str, Any] = {
            "bar": bar,
            "state": state,
            "LONG": "LONG",
            "SHORT": "SHORT",
            "MARKET": "MARKET",
            "LIMIT": "LIMIT",
            "STOP": "STOP",
            "LIMITSTOP": "LIMITSTOP",
        }
        self._run_block(self._function.body, scope, commands)
        return tuple(commands)

    def _validate_block(self, statements: Iterable[ast.stmt]) -> None:
        for statement in statements:
            if isinstance(statement, ast.If):
                self._validate_expr(statement.test)
                self._validate_block(statement.body)
                self._validate_block(statement.orelse)
            elif isinstance(statement, ast.Expr):
                self._validate_action(statement.value)
            elif isinstance(statement, ast.Assign):
                if (
                    len(statement.targets) != 1
                    or not isinstance(statement.targets[0], ast.Name)
                    or statement.targets[0].id in {"bar", "state", "LONG", "SHORT"}
                ):
                    self._invalid(statement)
                self._validate_expr(statement.value)
            elif isinstance(statement, ast.For):
                if not isinstance(statement.target, ast.Name) or statement.orelse:
                    self._invalid(statement)
                self._validate_expr(statement.iter)
                self._validate_block(statement.body)
            elif isinstance(statement, ast.Return):
                if statement.value is not None:
                    self._invalid(statement)
            elif not isinstance(statement, ast.Pass):
                self._invalid(statement)

    def _validate_action(self, node: ast.AST) -> None:
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Name):
            self._invalid(node)
        name = node.func.id
        allowed = _ACTIONS.get(name)
        if allowed is None or node.args:
            self._invalid(node)
        keys = [keyword.arg for keyword in node.keywords]
        if any(key is None for key in keys) or len(set(keys)) != len(keys):
            self._invalid(node)
        if set(keys) - allowed or _REQUIRED[name] - set(keys):
            raise DSLValidationError("invalid arguments for {}".format(name))
        arguments = {keyword.arg: keyword.value for keyword in node.keywords}
        price = arguments.get("price")
        if (
            price is not None
            and not (isinstance(price, ast.Constant) and price.value is None)
            and "limit" not in arguments
        ):
            raise DSLValidationError("priced actions require limit=LIMIT, STOP, or LIMITSTOP")
        for keyword in node.keywords:
            self._validate_expr(keyword.value)

    def _validate_expr(self, node: ast.AST) -> None:
        allowed = (
            ast.Constant,
            ast.Name,
            ast.Attribute,
            ast.Subscript,
            ast.List,
            ast.Tuple,
            ast.UnaryOp,
            ast.BinOp,
            ast.BoolOp,
            ast.Compare,
            ast.Call,
            ast.Load,
            ast.And,
            ast.Or,
            ast.Not,
            ast.USub,
            ast.UAdd,
            ast.Add,
            ast.Sub,
            ast.Mult,
            ast.Div,
            ast.Mod,
            ast.Eq,
            ast.NotEq,
            ast.Lt,
            ast.LtE,
            ast.Gt,
            ast.GtE,
        )
        if not isinstance(node, allowed):
            self._invalid(node)
        if isinstance(node, ast.Attribute):
            if node.attr.startswith("__"):
                self._invalid(node)
            self._validate_expr(node.value)
        elif isinstance(node, ast.Subscript):
            self._validate_expr(node.value)
            self._validate_expr(node.slice)
        elif isinstance(node, (ast.List, ast.Tuple)):
            for item in node.elts:
                self._validate_expr(item)
        elif isinstance(node, ast.UnaryOp):
            self._validate_expr(node.operand)
        elif isinstance(node, ast.BinOp):
            self._validate_expr(node.left)
            self._validate_expr(node.right)
        elif isinstance(node, ast.BoolOp):
            for value in node.values:
                self._validate_expr(value)
        elif isinstance(node, ast.Compare):
            self._validate_expr(node.left)
            for comparator in node.comparators:
                self._validate_expr(comparator)
            if any(type(op) not in _COMPARE for op in node.ops):
                self._invalid(node)
        elif isinstance(node, ast.Call):
            self._validate_action(node)

    def _run_block(
        self,
        statements: Iterable[ast.stmt],
        scope: Dict[str, Any],
        commands: List[StrategyCommand],
    ) -> bool:
        for statement in statements:
            if isinstance(statement, ast.If):
                branch = (
                    statement.body
                    if self._eval(statement.test, scope, commands)
                    else statement.orelse
                )
                if not self._run_block(branch, scope, commands):
                    return False
            elif isinstance(statement, ast.Expr):
                self._eval(statement.value, scope, commands)
            elif isinstance(statement, ast.Assign):
                scope[statement.targets[0].id] = self._eval(statement.value, scope, commands)
            elif isinstance(statement, ast.For):
                values = self._eval(statement.iter, scope, commands)
                if not isinstance(values, (tuple, list)) or len(values) > 1000:
                    raise DSLValidationError("for loops require a list of at most 1000 items")
                name = statement.target.id
                for value in values:
                    scope[name] = value
                    if not self._run_block(statement.body, scope, commands):
                        return False
                scope.pop(name, None)
            elif isinstance(statement, ast.Return):
                return False
        return True

    def _eval(self, node: ast.AST, scope: Dict[str, Any], commands: List[StrategyCommand]) -> Any:
        if isinstance(node, ast.Constant):
            if isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
                return Decimal(str(node.value))
            return node.value
        if isinstance(node, ast.Name):
            if node.id not in scope:
                raise DSLValidationError("unknown name: {}".format(node.id))
            return scope[node.id]
        if isinstance(node, ast.Attribute):
            owner = self._eval(node.value, scope, commands)
            allowed = (
                _BAR_FIELDS
                if hasattr(owner, "timeframe") and hasattr(owner, "close")
                else (
                    _STATE_FIELDS
                    if hasattr(owner, "current_bar") and hasattr(owner, "positions")
                    else (
                        _POSITION_FIELDS
                        if hasattr(owner, "signed_volume")
                        else (
                            _ORDER_FIELDS
                            if hasattr(owner, "limit_price") and hasattr(owner, "bars_waited")
                            else _SAFE_FIELDS.get(type(owner).__name__.lower(), set())
                        )
                    )
                )
            )
            if node.attr not in allowed:
                raise DSLValidationError("attribute is not available in the DSL")
            return getattr(owner, node.attr)
        if isinstance(node, ast.Subscript):
            owner = self._eval(node.value, scope, commands)
            key = self._eval(node.slice, scope, commands)
            if not isinstance(owner, (tuple, list, dict, Mapping)):
                raise DSLValidationError("only state lists and mappings can be indexed")
            if isinstance(owner, (tuple, list)):
                if isinstance(key, Decimal):
                    if key != key.to_integral_value():
                        raise DSLValidationError("list indices must be integers")
                    key = int(key)
                if not isinstance(key, int) or isinstance(key, bool):
                    raise DSLValidationError("list indices must be integers")
            return owner[key]
        if isinstance(node, (ast.List, ast.Tuple)):
            values = [self._eval(item, scope, commands) for item in node.elts]
            return values if isinstance(node, ast.List) else tuple(values)
        if isinstance(node, ast.UnaryOp):
            value = self._eval(node.operand, scope, commands)
            if isinstance(node.op, ast.Not):
                return not value
            return -value if isinstance(node.op, ast.USub) else +value
        if isinstance(node, ast.BinOp):
            operation = _BINARY.get(type(node.op))
            if operation is None:
                self._invalid(node)
            return operation(
                self._eval(node.left, scope, commands), self._eval(node.right, scope, commands)
            )
        if isinstance(node, ast.BoolOp):
            if isinstance(node.op, ast.And):
                result = True
                for value in node.values:
                    result = self._eval(value, scope, commands)
                    if not result:
                        return result
                return result
            for value in node.values:
                result = self._eval(value, scope, commands)
                if result:
                    return result
            return result
        if isinstance(node, ast.Compare):
            left = self._eval(node.left, scope, commands)
            for operation, comparator in zip(node.ops, node.comparators):
                right = self._eval(comparator, scope, commands)
                if not _COMPARE[type(operation)](left, right):
                    return False
                left = right
            return True
        if isinstance(node, ast.Call):
            arguments = {
                keyword.arg: self._eval(keyword.value, scope, commands) for keyword in node.keywords
            }
            commands.append(StrategyCommand(node.func.id, arguments))
            return None
        raise DSLValidationError("unsupported expression")

    @staticmethod
    def _invalid(node: ast.AST) -> None:
        raise DSLValidationError(
            "line {}: unsupported DSL syntax".format(getattr(node, "lineno", 1))
        )
