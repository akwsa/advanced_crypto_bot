"""Bounded public ranking for the bot's liquid IDR universe."""
import logging
import math
import re
import time
from dataclasses import dataclass

import requests

logger = logging.getLogger(__name__)
REFRESH_SECONDS = 300
MAX_AGE_SECONDS = 900
MIN_VOLUME_IDR = 500_000_000
WINDOW_SECONDS = 900
CANDIDATE_LIMIT = 24
PAIR_LIMIT = 10
TRADE_LIMIT = 500
MIN_RECENT_TRADES = 10

def pair_key(pair):
    return str(pair or "").strip().lower().replace("/", "").replace("_", "").replace("-", "")

def trade_count(rows, now):
    if not isinstance(rows, list):
        raise ValueError("unexpected public trades response")
    ids = {}
    for row in rows:
        tid, ts = str(row["id"]), int(row["time"])/1000
        if tid in ids and ids[tid] != ts:
            raise ValueError("conflicting trade IDs")
        ids[tid] = ts
    return sum(now-WINDOW_SECONDS <= ts <= now+5 for ts in ids.values())

@dataclass(frozen=True)
class RankedPair:
    pair: str
    volume: float
    recent_trades: int

class LiquidUniverse:
    def __init__(self):
        self.snapshot = (None, ())

    def current(self, now=None):
        last, rows = self.snapshot
        age = (time.monotonic() if now is None else now) - last if last is not None else None
        return rows if age is not None and 0 <= age <= MAX_AGE_SECONDS else ()

    def allows(self, symbol):
        return any(r.pair == pair_key(symbol) for r in self.current())

def fetch_liquid_rank(get_tickers, session_factory=requests.Session, clock=time.time):
    raw = get_tickers()
    if not raw:
        raise ValueError("ticker snapshot unavailable")
    volumes = {}
    for row in raw:
        try:
            key = pair_key(row["pair"])
            volume = float(row["volume"])
        except (KeyError, ValueError, TypeError):
            continue
        if re.fullmatch(r"[a-z0-9]+idr", key) and math.isfinite(volume) and volume >= MIN_VOLUME_IDR:
            volumes[key] = max(volume, volumes.get(key, 0))
    candidates = sorted(volumes, key=lambda k: (-volumes[k], k))[:CANDIDATE_LIMIT]
    if not candidates:
        raise ValueError("no eligible IDR ticker data")
    observations, success = [], 0
    now = clock()
    with session_factory() as session:
        for key in candidates:
            try:
                res = session.get("https://api.indodax.com/api/v2/trades",
                                  params={"symbol":key.upper(),"limit":TRADE_LIMIT}, timeout=(2.5,4))
                if res.status_code == 429:
                    raise RuntimeError("public trade API rate limit; retain previous ranking")
                res.raise_for_status()
                recent = trade_count(res.json(), now)
            except (requests.RequestException, ValueError, TypeError, KeyError, OverflowError):
                continue
            success += 1
            if recent >= MIN_RECENT_TRADES:
                observations.append(RankedPair(key,volumes[key],recent))
    if success < math.ceil(len(candidates)*0.75) or not observations:
        raise ValueError("insufficient recent trade coverage")
    return tuple(sorted(observations,key=lambda r:(-r.recent_trades,-r.volume,r.pair))[:PAIR_LIMIT])

def monitored_pairs(ranked, protected):
    """Protection has precedence, including during feed outages."""
    return set(protected) | {p.pair for p in ranked}
