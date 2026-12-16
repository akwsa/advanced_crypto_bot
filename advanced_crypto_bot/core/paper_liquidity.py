"""Two-sided public market depth and trade activity gates for paper entries."""
import math
import time
from dataclasses import dataclass

import requests

from autotrade.paper_fill_guard import buy_within_limit
from autotrade.paper_quick_exit import BUY_FEE_FLOOR, SELL_FEE_FLOOR

PUBLIC_DEPTH = "https://api.indodax.com/api/v2/depth"
REFERENCE_IDR = 1_250_000
MAX_ROUND_TRIP = 0.015
MAX_SPREAD = 0.003
PAPER_PAIR_LIMIT = 8
MIN_15M_TRADES = 10
MIN_60M_TRADES = 20
BUFFER = 0.001


def _positive(value):
    try:
        result = float(value)
    except (ValueError, TypeError, OverflowError):
        return 0.0
    return result if math.isfinite(result) and result > 0 else 0.0


@dataclass(frozen=True)
class Activity:
    recent_trades: int
    recent_idr: float
    hour_trades: int
    hour_idr: float
    active_recent_buckets: int
    largest_recent_idr: float

    def qualifies(self):
        return (
            self.recent_trades >= MIN_15M_TRADES
            and self.hour_trades >= MIN_60M_TRADES
            and self.recent_idr >= 10 * REFERENCE_IDR
            and self.hour_idr >= 20 * REFERENCE_IDR
            and self.active_recent_buckets >= 2
            and self.largest_recent_idr <= self.recent_idr * 0.50
        )


def measure_activity(rows, now):
    if not isinstance(rows, list):
        raise ValueError("unexpected public trades response")
    unique = {}
    for row in rows:
        trade_id, timestamp = str(row["id"]), int(row["time"]) / 1000
        quote_idr = _positive(row.get("quoteQty"))
        if not quote_idr:
            quote_idr = _positive(_positive(row.get("price")) * _positive(row.get("qty")))
        if not quote_idr:
            raise ValueError("invalid trade notional")
        item = (timestamp, quote_idr)
        if trade_id in unique and unique[trade_id] != item:
            raise ValueError("conflicting trade IDs")
        unique[trade_id] = item
    hour = [(max(now - ts, 0), value) for ts, value in unique.values() if now - 3600 <= ts <= now + 5]
    recent = [(age, value) for age, value in hour if age < 900]
    return Activity(
        len(recent), math.fsum(value for _, value in recent),
        len(hour), math.fsum(value for _, value in hour),
        len({int(age // 300) for age, _ in recent}),
        max((value for _, value in recent), default=0.0),
    )


@dataclass(frozen=True)
class BookCheck:
    reason: str
    cost: float = 0.0
    spread: float = 0.0
    buy_vwap: float = 0.0

    @property
    def allowed(self):
        return self.reason == "ok"


def _levels(book, key, reverse=False):
    raw = book[key]
    if not isinstance(raw, list):
        raise ValueError("invalid order-book levels")
    levels = [(_positive(row[0]), _positive(row[1])) for row in raw]
    if any(not price or not amount for price, amount in levels):
        raise ValueError("invalid order-book level")
    if len({price for price, _ in levels}) != len(levels):
        raise ValueError("duplicate order-book price")
    return sorted(levels, reverse=reverse)


def _walk(levels, amount):
    remaining, notional = amount, 0.0
    for price, size in levels:
        take = min(size, remaining)
        notional += take * price
        remaining -= take
        if remaining <= amount * 1e-10:
            return notional / amount
    return None


def evaluate_book(book, *, amount=None, notional=REFERENCE_IDR, fee=0.003, buffer=BUFFER, buy_limit=None):
    if not isinstance(book, dict):
        return BookCheck("book_unavailable")
    try:
        bids, asks = _levels(book, "bids", True), _levels(book, "asks")
    except (KeyError, TypeError, ValueError, IndexError, OverflowError):
        return BookCheck("book_invalid")
    if not bids or not asks or bids[0][0] >= asks[0][0]:
        return BookCheck("book_one_sided_or_crossed")
    bid, ask = bids[0][0], asks[0][0]
    spread = (ask - bid) / ((ask + bid) / 2)
    if spread > MAX_SPREAD:
        return BookCheck("wide_spread", spread=spread)
    size = _positive(amount if amount is not None else _positive(notional) / ask)
    if not size:
        return BookCheck("invalid_size")
    fee, buffer = _positive(fee), max(_positive(buffer), BUFFER)
    if fee >= 1 or buffer >= 1:
        return BookCheck("invalid_cost_settings")
    if buy_limit is not None:
        asks = [(p, q) for p, q in asks if buy_within_limit(p * (1 + buffer), buy_limit)]
    buy, sell = _walk(asks, size), _walk(bids, size)
    if buy is None or sell is None:
        return BookCheck("insufficient_two_sided_depth", spread=spread)
    cost = 1 - (sell * (1 - buffer) * (1 - max(fee, SELL_FEE_FLOOR))) / (
        buy * (1 + buffer) * (1 + max(fee, BUY_FEE_FLOOR))
    )
    return BookCheck("ok" if cost <= MAX_ROUND_TRIP else "round_trip_too_expensive", cost, spread, buy)


def request_public_book(session, pair):
    response = session.get(
        PUBLIC_DEPTH, params={"symbol": pair.upper(), "limit": 30}, timeout=(2.5, 4)
    )
    if response.status_code == 429:
        raise RuntimeError("public order-book API rate limited")
    response.raise_for_status()
    return response.json()


def check_fresh_book(pair, amount, fee, buffer, *, buy_limit=None):
    started = time.monotonic()
    try:
        with requests.Session() as session:
            book = request_public_book(session, pair)
    except (requests.RequestException, ValueError, RuntimeError):
        return BookCheck("book_unavailable")
    if time.monotonic() - started > 5:
        return BookCheck("book_stale")
    return evaluate_book(book, amount=amount, fee=fee, buffer=buffer, buy_limit=buy_limit)
