"""Trade-tape confirmation for automatic Telegram alerts; never used to place orders."""
import asyncio
import logging
import math
import re
import time
from threading import Lock
from dataclasses import dataclass

import requests

logger = logging.getLogger(__name__)
WATCHED_PAIRS = frozenset({"xrpidr", "edenidr"})
_PAIR_LOCKS = {pair: Lock() for pair in WATCHED_PAIRS}
_RECENT = {}


def pair_key(pair):
    return re.sub(r"[_/\-\s]", "", str(pair).lower())


def needs_order_flow(pair):
    return pair_key(pair) in WATCHED_PAIRS


@dataclass(frozen=True)
class Window:
    buy: float
    sell: float
    count: int
    largest_buy: float
    largest_sell: float

    @property
    def delta(self):
        return self.buy - self.sell


def summarize(trades, now):
    """Skip confirmation unless the tape actually covers the full hour."""
    if not isinstance(trades, list) or not trades:
        raise ValueError("empty or invalid tape")
    by_id = {}
    for row in trades:
        tid = str(row["tid"])
        side, ts = row["type"], int(row["date"])
        price, amount = float(row["price"]), float(row["amount"])
        value = price * amount
        if (not tid or side not in {"buy", "sell"} or ts <= 0
                or not math.isfinite(value) or price <= 0 or amount <= 0):
            raise ValueError("invalid trade")
        trade = (ts, side, value)
        if tid in by_id and by_id[tid] != trade:
            raise ValueError("conflicting trade ID")
        by_id[tid] = trade
    tape = list(by_id.values())
    newest = max(t[0] for t in tape)
    if newest > now + 5 or newest < now - 300 or min(t[0] for t in tape) > now - 3600:
        raise ValueError("stale tape or incomplete 60-minute coverage")
    windows = {}
    for minutes in (5, 15, 60):
        buy = [v for t, s, v in tape if now - minutes * 60 < t <= now and s == "buy"]
        sell = [v for t, s, v in tape if now - minutes * 60 < t <= now and s == "sell"]
        windows[minutes] = Window(sum(buy), sum(sell), len(buy) + len(sell),
                                  max(buy, default=0), max(sell, default=0))
    return windows


def confirmation(windows, recommendation):
    buy_side = recommendation.strip().upper() == "STRONG_BUY"
    direction = 1 if buy_side else -1
    short, long = windows[15], windows[60]
    if short.count < 8 or long.count < 20:
        return "insufficient trades"
    if direction * short.delta < 0.10 * (short.buy + short.sell) or direction * long.delta <= 0:
        return "15m and 60m do not confirm direction"
    total, largest = (short.buy, short.largest_buy) if buy_side else (short.sell, short.largest_sell)
    if total <= 0 or largest > 0.50 * total:
        return "one trade dominates the confirming side"
    return None


def _fetch(pair):
    with _PAIR_LOCKS[pair]:
        cached = _RECENT.get(pair)
        if cached and time.monotonic() - cached[0] <= 10:
            return cached[1]
        response = requests.get(f"https://indodax.com/api/trades/{pair}", timeout=(2, 3))
        response.raise_for_status()
        windows = summarize(response.json(), time.time())
        _RECENT[pair] = (time.monotonic(), windows)
        return windows


async def check_telegram_order_flow(pair, recommendation):
    """Return (allow, HTML-safe summary). Other pairs keep their existing behavior."""
    if not needs_order_flow(pair):
        return True, ""
    if not isinstance(recommendation, str) or recommendation.strip().upper() not in {"STRONG_BUY", "STRONG_SELL"}:
        return False, ""
    try:
        windows = await asyncio.wait_for(
            asyncio.to_thread(_fetch, pair_key(pair)), timeout=6
        )
        reason = confirmation(windows, recommendation)
    except (ValueError, OverflowError, TypeError, KeyError, TimeoutError, requests.RequestException) as exc:
        reason = f"data unavailable ({type(exc).__name__})"
    if reason:
        logger.info("[ORDER_FLOW_ALERT_HELD] %s %s: %s", pair, recommendation, reason)
        return False, ""
    logger.info("[ORDER_FLOW_ALERT_CONFIRMED] %s %s", pair, recommendation)
    lines = ["<b>Order flow Indodax</b>"]
    for minutes, w in windows.items():
        lines.append(f"{minutes}m: beli Rp{w.buy:,.0f} | jual Rp{w.sell:,.0f} | delta Rp{w.delta:+,.0f}")
    return True, "\n\n" + "\n".join(line.replace(",", ".") for line in lines)
