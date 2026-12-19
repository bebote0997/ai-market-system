"""What ``ExnessBroker`` calls. A live transport and a fake one implement the same two methods.

The live transport speaks the documented REST paths. WebSocket frames update the quote book; tests push ticks
directly. A partial close is ``DELETE /positions/{id}?volume=`` and is sent only when the volume is smaller
than the open position.
"""
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
import logging
from typing import Optional, Protocol

from execution.broker_port import BrokerBalance
from execution.exness_brakes import MemoryFlags
from execution.exness_sizing import spec_from_conditions
from execution.exness_stream import QuoteBook


LOG = logging.getLogger("ai_floor.exness")


@dataclass(frozen=True)
class Position:
    ticket: str
    symbol: str
    side: str
    volume: Decimal
    price: Decimal
    stop: Optional[Decimal] = None
    target: Optional[Decimal] = None
    comment: str = ""
    opened_at: Optional[datetime] = None
    profit: float | None = None  # display only, from the snapshot already read; sizing does not use it


@dataclass(frozen=True)
class WorkingOrder:
    ticket: str
    symbol: str
    side: str
    volume: Decimal
    price: Decimal
    stop: Optional[Decimal] = None
    target: Optional[Decimal] = None
    kind: str = "limit"
    position_id: Optional[str] = None


@dataclass(frozen=True)
class Book:
    balance: Optional[BrokerBalance]
    positions: tuple
    orders: tuple
    instruments: tuple
    specs: dict
    quotes: QuoteBook
    currency: str = ""
    orders_present: bool = True
    sltp_ids: tuple = ()

    def token(self):
        positions = tuple((p.ticket, p.side, format(p.volume, "f")) for p in self.positions)
        orders = tuple((o.ticket, o.kind, format(o.volume, "f")) for o in self.orders)
        quote = None if self.quotes.bid is None else (format(self.quotes.bid, "f"), format(self.quotes.ask, "f"),
                                                      self.quotes.connected)
        return positions, orders, quote


@dataclass(frozen=True)
class Command:
    idempotency_key: str
    kind: str
    symbol: str
    side: Optional[str] = None
    volume: Optional[Decimal] = None
    price: Optional[Decimal] = None
    stop: Optional[Decimal] = None
    target: Optional[Decimal] = None
    position_ref: Optional[str] = None


@dataclass(frozen=True)
class CommandResult:
    status: str
    idempotency_key: str
    broker_ref: Optional[str] = None
    reason: Optional[str] = None


class ExnessTransport(Protocol):
    def read_state(self) -> Book: ...

    def submit(self, command: Command) -> CommandResult: ...


def _snapshot_profit(item):
    """Unrealized P/L already on the position snapshot. Same keys as ``ui.liquid.live``.

    Display only. A missing or unreadable value stays ``None`` and is not turned into zero.
    """
    if not isinstance(item, dict):
        return None
    raw = item.get("profit", item.get("unrealized_pnl", item.get("floating_pnl")))
    number = _dec(raw)
    if number is None:
        return None
    return float(number)


def _dec(value):
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, float):
        if value != value or value in (float("inf"), float("-inf")):
            return None
        value = str(value)
    try:
        out = Decimal(value) if isinstance(value, int) else Decimal(str(value).strip())
    except (ArithmeticError, ValueError):
        return None
    return out if out.is_finite() else None


def _ticket(value):
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int) or (isinstance(value, str) and value.strip()):
        return str(value).strip()
    return None


def _account_currency(account, state):
    """Live currency is ``settings.currency``. Older payloads may still put it on the state or the account."""
    settings = account.get("settings") if isinstance(account, dict) and isinstance(account.get("settings"), dict) else {}
    for source in (settings.get("currency"), state.get("currency") if isinstance(state, dict) else None,
                   account.get("currency") if isinstance(account, dict) else None):
        if isinstance(source, str) and source.strip():
            return source.strip().upper()
    return None


def _jpy_price(quotes):
    slot = quotes.quote("USDJPY") if quotes is not None else None
    if slot is None or slot.tick_at is None or slot.bid is None:
        return None
    if slot.ask is not None:
        return (slot.bid + slot.ask) / 2
    return slot.bid


_SLTP_DONE = ("filled", "cancelled", "canceled", "rejected")


def _order_kind(item):
    for key in ("order_type", "type"):
        value = item.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip().lower()
    return ""


def _snapshot_orders(snapshot):
    """``(orders, sltp_ids)``. ``orders`` is None when the field is missing or not a list.

    ``sltp_ids`` is ``(order_id, position_id)`` for every sltp row, including one with no side.
    Those rows never become working orders, but a replace still has to cancel them.
    """
    if not isinstance(snapshot, dict) or "orders" not in snapshot or not isinstance(snapshot.get("orders"), list):
        return None, ()
    ids = []
    for item in snapshot["orders"]:
        if not isinstance(item, dict) or _order_kind(item) != "sltp":
            continue
        order_id = _ticket(item.get("order_id") if item.get("order_id") is not None else item.get("id"))
        position_id = _ticket(item.get("position_id"))
        if order_id and position_id:
            ids.append((order_id, position_id))
    return snapshot["orders"], tuple(ids)


def _sltp_by_position(items):
    """``{position_id: (stop, target)}`` from active ``sltp`` orders.

    The OpenAPI Position object has no stop or take-profit. Those prices live on a separate order with
    ``order_type`` or ``type`` ``sltp`` and ``position_id``. Its direction, price and volume may be omitted.
    """
    found = {}
    for item in items:
        if not isinstance(item, dict) or _order_kind(item) != "sltp":
            continue
        state = item.get("state")
        if isinstance(state, str) and state.strip().lower() in _SLTP_DONE:
            continue
        ref = _ticket(item.get("position_id"))
        if ref is None:
            continue
        stop, target = _dec(item.get("stop_loss_price")), _dec(item.get("take_profit_price"))
        prior_stop, prior_target = found.get(ref, (None, None))
        found[ref] = (stop if stop is not None else prior_stop, target if target is not None else prior_target)
    return found


class FakeExnessTransport:
    """In-memory terminal. The same idempotency key never opens a second position."""

    name = "fake"

    def __init__(self, *, clock=None):
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self.flags = MemoryFlags()
        self.balance = None
        self.positions = []
        self.orders = []
        self.instruments = ("EURUSD",)
        self.conditions = {}
        self.quotes = QuoteBook()
        self.commands = []
        self._done = {}
        self._seq = 0
        self.fail = None

    def get_flag(self, key):
        return self.flags.get_flag(key)

    def set_flag(self, key, value):
        self.flags.set_flag(key, value)

    def push_tick(self, bid, ask, at=None, symbol=None):
        self.quotes.note_tick(bid, ask, self._clock() if at is None else at, symbol=symbol)

    def read_state(self):
        if self.fail == "read":
            raise RuntimeError("fake read failed")
        specs = {}
        currency = None if self.balance is None else self.balance.currency
        jpy = _jpy_price(self.quotes)
        for name, payload in self.conditions.items():
            spec, _reason = spec_from_conditions(payload, currency, jpy if name == "USDJPY" else None)
            if spec is not None:
                specs[name] = spec
        return Book(self.balance, tuple(self.positions), tuple(self.orders), tuple(self.instruments), specs,
                    self.quotes, currency or "", orders_present=getattr(self, "orders_present", True),
                    sltp_ids=tuple(getattr(self, "sltp_ids", ())))

    def submit(self, command):
        prior = self._done.get(command.idempotency_key)
        if prior is not None:
            return prior
        if self.fail == "submit":
            raise RuntimeError("fake submit failed")
        self._seq += 1
        ref = str(self._seq)
        if command.kind == "MARKET":
            # comment echoes the client id sent on POST /positions. The position id remains the broker ref.
            self.positions.append(Position(ref, command.symbol, command.side, command.volume, command.price,
                                           command.stop, command.target, command.idempotency_key, self._clock()))
            result = CommandResult("ACCEPTED", command.idempotency_key, ref, "filled")
        elif command.kind == "LIMIT":
            self.orders.append(WorkingOrder(ref, command.symbol, command.side, command.volume, command.price,
                                            command.stop, command.target, "limit"))
            result = CommandResult("ACCEPTED", command.idempotency_key, ref, "resting")
        elif command.kind == "CANCEL":
            before = len(self.orders)
            self.orders = [o for o in self.orders if o.ticket != command.position_ref]
            result = (CommandResult("ACCEPTED", command.idempotency_key, command.position_ref, "cancelled")
                      if len(self.orders) != before else CommandResult("REJECTED", command.idempotency_key, None, "order_not_found"))
        elif command.kind == "CLOSE":
            found = next((p for p in self.positions if p.ticket == command.position_ref), None)
            if found is None:
                result = CommandResult("REJECTED", command.idempotency_key, None, "position_not_found")
            elif command.volume is not None and command.volume < found.volume:
                self.positions = [Position(found.ticket, found.symbol, found.side, found.volume - command.volume,
                                           found.price, found.stop, found.target, found.comment, found.opened_at,
                                           found.profit)
                                  if p.ticket == found.ticket else p for p in self.positions]
                result = CommandResult("ACCEPTED", command.idempotency_key, command.position_ref, "partial")
            elif command.volume is not None and command.volume > found.volume:
                result = CommandResult("REJECTED", command.idempotency_key, None, "volume_invalid")
            else:
                self.positions = [p for p in self.positions if p.ticket != command.position_ref]
                result = CommandResult("ACCEPTED", command.idempotency_key, command.position_ref, "closed")
        elif command.kind == "MODIFY":
            found = any(p.ticket == command.position_ref for p in self.positions)
            result = (CommandResult("ACCEPTED", command.idempotency_key, command.position_ref, "modified") if found
                      else CommandResult("REJECTED", command.idempotency_key, None, "position_not_found"))
        else:
            result = CommandResult("REJECTED", command.idempotency_key, None, "kind_not_supported")
        self._done[command.idempotency_key] = result
        self.commands.append(command)
        return result


def _side(value):
    if value in ("buy", "LONG"):
        return "LONG"
    if value in ("sell", "SHORT"):
        return "SHORT"
    return None


def _opened_at(item):
    """Hora de apertura. ``open_time`` vacío cae a ``create_time``. Si falta o no se lee, None."""
    if not isinstance(item, dict):
        return None
    raw = item.get("open_time")
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        raw = item.get("create_time")
    if isinstance(raw, datetime):
        parsed = raw
    elif isinstance(raw, str) and raw.strip():
        text = raw.strip()
        if text.endswith(("Z", "z")):
            text = text[:-1] + "+00:00"
        try:
            parsed = datetime.fromisoformat(text)
        except ValueError:
            return None
    else:
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None
    return parsed


class RestExnessTransport:
    """Live transport. ``client`` is an ``ExnessClient``. Ticks are pushed by the WebSocket loop via ``quotes``."""

    name = "exness_rest"

    def __init__(self, client, *, quotes=None):
        self._client = client
        self.quotes = quotes or QuoteBook()
        self.flags = MemoryFlags()

    def get_flag(self, key):
        return self.flags.get_flag(key)

    def set_flag(self, key, value):
        self.flags.set_flag(key, value)

    def read_state(self):
        account_id = self._client.account_id
        account = self._client.get_json(f"/v1/configuration/accounts/{account_id}/account")
        snapshot = self._client.get_json(f"/v1/trading/accounts/{account_id}/snapshot")
        listed = self._client.get_json(f"/v1/configuration/accounts/{account_id}/instruments")
        state = snapshot.get("account_state") if isinstance(snapshot.get("account_state"), dict) else {}
        balance = _dec(state.get("balance"))
        equity = _dec(state.get("equity"))
        margin = _dec(state.get("used_margin"))
        currency = _account_currency(account, state)
        money = None
        if balance is not None and equity is not None and balance >= 0 and equity >= 0 and currency:
            money = BrokerBalance(balance, equity, margin if margin is not None and margin >= 0 else None, currency)
        names = listed.get("instruments") if isinstance(listed.get("instruments"), list) else []
        instruments = tuple(item for item in names if isinstance(item, str))
        specs = {}
        jpy = _jpy_price(self.quotes)
        from execution.account2_controls import allowed_symbols
        allowed = allowed_symbols(getattr(self._client, "_env", None))
        for name in instruments:
            if name not in allowed:
                continue
            payload = self._client.get_json(
                f"/v1/configuration/accounts/{account_id}/instruments/{name}/conditions")
            spec, _reason = spec_from_conditions(
                payload, currency, jpy if str(name).endswith("JPY") else None)
            if spec is not None:
                specs[name] = spec
        positions, orders = [], []
        raw_orders, sltp_ids = _snapshot_orders(snapshot)
        protection = _sltp_by_position(raw_orders or [])
        for item in snapshot.get("positions") or []:
            if not isinstance(item, dict):
                continue
            side = _side(item.get("side") or item.get("direction"))
            state_name = item.get("state")
            if side is None or (isinstance(state_name, str) and state_name.strip().lower() == "closed"):
                continue
            volume, price = _dec(item.get("volume")), _dec(item.get("open_price") if item.get("open_price") is not None else item.get("price"))
            ticket = _ticket(item.get("position_id") if item.get("position_id") is not None else item.get("id"))
            if volume is None or price is None or ticket is None:
                continue
            comment = item.get("comment") if isinstance(item.get("comment"), str) and item.get("comment") else item.get("client_request_id")
            linked_stop, linked_target = protection.get(ticket, (None, None))
            stop, target = _dec(item.get("stop_loss_price")), _dec(item.get("take_profit_price"))
            positions.append(Position(ticket, str(item.get("instrument") or ""), side, volume, price,
                                      stop if stop is not None else linked_stop,
                                      target if target is not None else linked_target,
                                      comment if isinstance(comment, str) else "",
                                      _opened_at(item), _snapshot_profit(item)))
        for item in snapshot.get("orders") or []:
            if not isinstance(item, dict):
                continue
            side = _side(item.get("side") or item.get("direction"))
            if side is None:
                continue
            volume, price = _dec(item.get("volume")), _dec(item.get("price"))
            ticket = _ticket(item.get("order_id") if item.get("order_id") is not None else item.get("id"))
            if volume is None or price is None or ticket is None:
                continue
            kind = item.get("order_type") if isinstance(item.get("order_type"), str) and item.get("order_type") else "limit"
            orders.append(WorkingOrder(ticket, str(item.get("instrument") or ""), side, volume, price,
                                       _dec(item.get("stop_loss_price")), _dec(item.get("take_profit_price")), kind))
        return Book(money, tuple(positions), tuple(orders), instruments, specs, self.quotes,
                    "" if money is None else money.currency,
                    orders_present=raw_orders is not None, sltp_ids=sltp_ids)

    def submit(self, command):
        account = self._client.account_id
        side = "buy" if command.side == "LONG" else "sell" if command.side == "SHORT" else None
        if command.kind == "MARKET":
            # Open position accepts comment. The client id is stored there so a restart can find the position.
            body = {"instrument": command.symbol, "side": side, "volume": format(command.volume, "f"),
                    "comment": command.idempotency_key}
            if command.stop is not None:
                body["stop_loss_price"] = format(command.stop, "f")
            if command.target is not None:
                body["take_profit_price"] = format(command.target, "f")
            path = f"/v1/trading/accounts/{account}/positions"
            method = "POST"
        elif command.kind == "LIMIT":
            body = {"instrument": command.symbol, "side": side, "volume": format(command.volume, "f"),
                    "type": "limit", "price": format(command.price, "f")}
            if command.stop is not None:
                body["stop_loss_price"] = format(command.stop, "f")
            if command.target is not None:
                body["take_profit_price"] = format(command.target, "f")
            path = f"/v1/trading/accounts/{account}/orders"
            method = "POST"
        elif command.kind == "CANCEL":
            body, method = None, "DELETE"
            path = f"/v1/trading/accounts/{account}/orders/{command.position_ref}"
        elif command.kind == "CLOSE":
            body, method = None, "DELETE"
            path = f"/v1/trading/accounts/{account}/positions/{command.position_ref}"
            if command.volume is not None:
                path += "?volume=" + format(command.volume, "f")
        elif command.kind == "MODIFY":
            # Position protection is a new sltp order. PATCH /orders/{id} only changes a pending order.
            body = {"type": "sltp", "position_id": command.position_ref}
            if command.stop is not None:
                body["stop_loss_price"] = format(command.stop, "f")
            if command.target is not None:
                body["take_profit_price"] = format(command.target, "f")
            method = "POST"
            path = f"/v1/trading/accounts/{account}/orders"
        else:
            return CommandResult("REJECTED", command.idempotency_key, None, "kind_not_supported")
        result = self._client.mutate(method, path, body, command.idempotency_key)
        status = result["status"]
        payload = result["payload"]
        if result.get("uncertain") or status >= 500 or status == 0:
            return CommandResult("UNKNOWN", command.idempotency_key, payload.get("operation_id"), "uncertain")
        if status == 429:
            return CommandResult("REJECTED", command.idempotency_key, None, "rate_limited")
        if status in (200, 202):
            # ACK is not a fill. UNKNOWN until a transaction_event or operation status says otherwise.
            return CommandResult("UNKNOWN", command.idempotency_key, payload.get("operation_id"),
                                 payload.get("status") or "accepted")
        reason = payload.get("error_message") if isinstance(payload.get("error_message"), str) else f"http_{status}"
        return CommandResult("REJECTED", command.idempotency_key, None, reason[:64])
