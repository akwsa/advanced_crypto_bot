"""Strict admission policy for unsolicited Indodax market signals on Telegram."""
import asyncio
import logging
import math
import re
import time
from threading import Lock

import requests

from signals.telegram_order_flow import confirmation, pair_key, summarize

logger = logging.getLogger("crypto_bot")
BASE = "https://indodax.com/api"
INTERVAL = 60
MAX_AGE = 150
TOP_LIMIT = 10
LABELS = frozenset({"STRONG_BUY", "STRONG_SELL"})
FEED_ERRORS = (ValueError, KeyError, TypeError, OverflowError, AttributeError, requests.RequestException)


def _label(value):
    return str(value or "").strip().upper().replace(" ", "_")


def choose_top_pairs(payload):
    ranked = {}
    for symbol, ticker in payload["tickers"].items():
        if not re.fullmatch(r"[a-z0-9]+_idr", symbol.lower()):
            continue
        try:
            volume = float(ticker.get("vol_idr", 0))
        except (TypeError, ValueError):
            continue
        if math.isfinite(volume) and volume > 0:
            ranked[pair_key(symbol)] = volume
    if len(ranked) < TOP_LIMIT:
        raise ValueError("incomplete ranking snapshot")
    return tuple(sorted(ranked, key=lambda k: (-ranked[k], k))[:TOP_LIMIT])


def merge_trade_pages(previous, new, now):
    """Only join confirmed overlapping pages; never invent coverage across a gap."""
    if not isinstance(new, list) or not new:
        raise ValueError("no trade page")
    current = {}
    for item in new:
        tid = str(item["tid"])
        if tid in current and current[tid] != item:
            raise ValueError("conflicting trade IDs")
        current[tid] = item
    overlap = previous.keys() & current.keys()
    if any(previous[k] != current[k] for k in overlap):
        raise ValueError("conflicting trade pages")
    merged = (previous | current) if overlap else current
    filtered = [k for k, v in merged.items() if now - 5400 <= int(v["date"]) <= now + 5]
    if len(filtered) > 60000:
        filtered = sorted(filtered, key=lambda k: int(merged[k]["date"]), reverse=True)[:60000]
    return {k: merged[k] for k in filtered}


class AlertHistory:
    def __init__(self, *, clock=time.time, steady=time.monotonic):
        self.clock, self.steady = clock, steady
        self.lock = Lock()
        self.top = ()
        self.ranked_at = None
        self.pages = {}
        self.fetched_at = {}

    def update_rank(self, payload):
        return self.set_ranked_pairs(choose_top_pairs(payload))

    def set_ranked_pairs(self, pairs):
        pairs = tuple(dict.fromkeys(pair_key(p) for p in pairs if p))[:TOP_LIMIT]
        with self.lock:
            changed = pairs != self.top
            self.top = pairs
            self.ranked_at = self.steady()
            self.pages = {k: v for k, v in self.pages.items() if k in pairs}
            self.fetched_at = {k: v for k, v in self.fetched_at.items() if k in pairs}
        if changed:
            logger.info("[TELEGRAM_TOP10] %s", ",".join(pairs))
        return pairs

    def update_page(self, key, rows):
        with self.lock:
            if key not in self.top:
                return
            previous = self.pages.get(key, {})
        merged = merge_trade_pages(previous, rows, self.clock())
        with self.lock:
            if key in self.top:
                self.pages[key] = merged
                self.fetched_at[key] = self.steady()

    def decision(self, pair, signal):
        key = pair_key(pair)
        rec = _label(signal.get("recommendation"))
        display = _label(signal.get("display_recommendation") or rec)
        signal_pair = pair_key(signal.get("pair") or pair)
        if rec not in LABELS or display != rec or signal_pair != key or signal.get("duplicate_filtered") or signal.get("execution_allowed") is False:
            return False, "", "candidate not strong or display/decision conflict"
        now = self.steady()
        with self.lock:
            if self.ranked_at is None or now - self.ranked_at > MAX_AGE:
                return False, "", "rank unavailable/stale"
            if key not in self.top:
                return False, "", "outside top 10 IDR"
            updated = self.fetched_at.get(key)
            if updated is None or now - updated > MAX_AGE:
                return False, "", "trade update unavailable/stale"
            page = self.pages.get(key, {})
        try:
            windows = summarize(list(page.values()), self.clock())
            reason = confirmation(windows, rec)
        except FEED_ERRORS:
            return False, "", "trade history invalid/incomplete (60m required)"
        details = ", ".join(f"{m}m={w.delta:+.0f} IDR/{w.count} trades" for m,w in windows.items())
        if reason:
            return False, "", f"{reason}; {details}"
        lines = ["<b>Riwayat transaksi Indodax • Top 10 IDR</b>"]
        for mins, w in windows.items():
            row = f"{mins}m ({w.count} transaksi): beli Rp{w.buy:,.0f} | jual Rp{w.sell:,.0f} | delta Rp{w.delta:+,.0f}"
            lines.append(row.replace(",", "."))
        return True, "\n\n" + "\n".join(lines), details


history = AlertHistory()


def _get(session, route):
    response = session.get(f"{BASE}/{route}", timeout=(2.5, 5))
    response.raise_for_status()
    return response.json()


def _collect_round(shutdown, rank_provider=None):
    # All requests are public, sequential and bounded; no exchange credentials.
    with requests.Session() as session:
        try:
            ranking = (history.update_rank(_get(session, "summaries")) if rank_provider is None
                       else history.set_ranked_pairs(rank_provider()))
        except FEED_ERRORS:
            logger.warning("[TELEGRAM_MARKET_FEED] ranking unavailable")
            return
        for key in ranking:
            if shutdown.is_set():
                break
            try:
                history.update_page(key, _get(session, f"trades/{key}"))
            except FEED_ERRORS:
                logger.info("[TELEGRAM_MARKET_FEED] history update unavailable for %s", key)


async def collect_alert_history(shutdown, rank_provider=None):
    while not shutdown.is_set():
        await asyncio.to_thread(_collect_round, shutdown, rank_provider)
        await asyncio.sleep(INTERVAL)


async def check_automatic_signal_alert(pair, signal):
    allow, summary, why = await asyncio.to_thread(history.decision, pair, signal)
    logger.info("[TELEGRAM_SIGNAL_%s] %s %s | %s",
                "PASS" if allow else "HELD", pair, _label(signal.get("recommendation")), why)
    return allow, summary
