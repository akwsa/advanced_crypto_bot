"""Public Indodax ticker_all only; no authenticated or trading API."""
import math
from decimal import Decimal
from .http import request_json, TransportError
from .model import PAIR, Quote, price

URL = "https://indodax.com/api/ticker_all"


def timestamp(value):
    if isinstance(value, bool):
        raise ValueError("invalid timestamp")
    stamp = float(value)
    if not math.isfinite(stamp) or stamp <= 0:
        raise ValueError("invalid timestamp")
    # The official ticker examples use seconds; general docs mention ms.
    return stamp / 1000 if stamp >= 100_000_000_000 else stamp


def fresh(quote, now, config):
    return -config.future_tolerance_seconds <= now - quote.timestamp <= config.max_quote_age_seconds


def parse_tickers(payload):
    if not isinstance(payload, dict) or not isinstance(payload.get("tickers"), dict):
        raise TransportError()
    quotes, listed = {}, set()
    for key, ticker in payload["tickers"].items():
        if not isinstance(key, str) or not PAIR.fullmatch(key):
            continue
        listed.add(key)
        if not isinstance(ticker, dict):
            continue
        try:
            value = ticker["last"]
            if isinstance(value, Decimal):
                value = format(value, "f") if value.is_finite() and -12 <= value.adjusted() <= 17 else ""
            quotes[key] = Quote(key, price(value), timestamp(ticker["server_time"]))
        except (ValueError, KeyError, OverflowError, TypeError):
            continue
    if not listed:
        raise TransportError()
    return quotes, listed


class Indodax:
    def __init__(self, config, request=request_json):
        self.config, self.request = config, request

    def fetch(self):
        return parse_tickers(self.request(URL, self.config.market_timeout_seconds))
