# Tujuan: Compare recorded Indodax signals with and without review, offline.
# Caller: python -m scripts.historical_replay.
# Dependensi: Python standard library and the shared DryRun limit guard.
# Main Functions: replay, candle_diagnostics, main.
# Side Effects: reads explicitly supplied data files, prints JSON; no trading.

"""Historical simulation, not a live bot or a backfill of production state."""

import argparse
from collections import Counter
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
import json
import re

from advanced_crypto_bot.autotrade.paper_fill_guard import buy_within_limit

ZERO = Decimal(0)
ONE = Decimal(1)
BP = Decimal(10000)
SHARES = Decimal("0.00000001")
PAIR = re.compile(r"[A-Z0-9]{2,24}IDR")


def number(value, allow_zero=False):
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError) as err:
        raise ValueError("invalid number") from err
    if not result.is_finite() or result < 0 or (not allow_zero and not result):
        raise ValueError("expected a finite positive number")
    return result


def time_value(value):
    if type(value) is not int or value <= 0:
        raise ValueError("expected an integer Unix UTC timestamp in seconds")
    return value


def symbol(value):
    if not isinstance(value, str) or not PAIR.fullmatch(value):
        raise ValueError("expected uppercase Indodax symbol, e.g. BTCIDR")
    return value


def levels(rows, *, bids=False):
    if not isinstance(rows, list):
        raise ValueError("expected book levels")
    parsed = []
    for row in rows:
        if not isinstance(row, list) or len(row) != 2:
            raise ValueError("expected [price, amount]")
        parsed.append((number(row[0]), number(row[1])))
    if len({p for p, _ in parsed}) != len(parsed):
        raise ValueError("duplicate book price")
    return sorted(parsed, reverse=bids)


def walk(book_side, qty, buffer, *, buy, limit=None):
    left, cost = qty, ZERO
    for price, available in book_side:
        price *= ONE + buffer if buy else ONE - buffer
        if buy and not buy_within_limit(price, limit):
            break
        size = min(left, available)
        cost += size * price
        left -= size
        if not left:
            return cost
    return None  # All-or-none, deliberately conservative; no invented partial fills.


@dataclass
class Account:
    start: Decimal
    cash: Decimal = field(init=False)
    peak: Decimal = field(init=False)
    drawdown: Decimal = ZERO
    realized: Decimal = ZERO
    orders: dict = field(default_factory=dict)
    positions: dict = field(default_factory=dict)
    counts: Counter = field(default_factory=Counter)

    def __post_init__(self):
        self.cash = self.peak = self.start

    def expire(self, now):
        for pair, order in list(self.orders.items()):
            if now >= order[1]:
                del self.orders[pair]
                self.counts["expired"] += 1

    def submit(self, pair, ts, action, limit, stake, ttl, buy_fee):
        if action == "SELL":
            if pair in self.orders and self.orders[pair][2] == "BUY":
                del self.orders[pair]
                self.counts["cancelled_by_sell_signal"] += 1
            if pair not in self.positions:
                return
        elif pair in self.positions:
            return
        if pair in self.orders:
            return
        reserved = sum((o[5] for o in self.orders.values()), ZERO)
        reserve = stake if action == "BUY" else ZERO
        if reserve > self.cash - reserved:
            self.counts["cash_rejected"] += 1
            return
        if action == "BUY":
            qty = (stake / (limit * (ONE + buy_fee))).quantize(SHARES, rounding="ROUND_DOWN")
            if not qty:
                self.counts["size_rejected"] += 1
                return
        else:
            qty = self.positions[pair][0]
        self.orders[pair] = (ts, ts + ttl, action, limit, qty, reserve)
        self.counts["orders"] += 1

    def on_book(self, pair, ts, book_ts, bids, asks, buy_fee, sell_fee, buffer):
        pending = self.orders.get(pair)
        if not pending or book_ts <= pending[0]:
            return
        _, _, action, limit, qty, _ = pending
        buy = action == "BUY"
        quote = walk(asks if buy else bids, qty, buffer, buy=buy, limit=limit)
        if quote is None:
            self.counts["snapshots_without_full_fill"] += 1
            return
        del self.orders[pair]
        self.counts["fills"] += 1
        if buy:
            paid = quote * (ONE + buy_fee)
            self.cash -= paid
            self.positions[pair] = (qty, paid)
            self.counts["buy_fills"] += 1
        else:
            received = quote * (ONE - sell_fee)
            _, paid = self.positions.pop(pair)
            self.cash += received
            self.realized += received - paid
            self.counts["sell_fills"] += 1

    def mark(self, marks, now, mark_age, sell_fee, buffer):
        mark = self.cash
        for pair, (qty, _) in self.positions.items():
            if pair not in marks or now - marks[pair][0] > mark_age:
                return None
            quote = walk(marks[pair][1], qty, buffer, buy=False)
            if quote is None:
                return None
            mark += quote * (ONE - sell_fee)
        self.peak = max(self.peak, mark)
        self.drawdown = max(self.drawdown, (self.peak - mark) / self.peak)
        return mark

    def report(self, marks, now, mark_age, sell_fee, buffer, complete):
        mark = self.mark(marks, now, mark_age, sell_fee, buffer)
        pnl = mark - self.start if mark is not None else None
        return dict(cash_idr=rounded(self.cash), realized_pnl_idr=rounded(self.realized),
                    equity_idr=rounded(mark), net_pnl_idr=rounded(pnl),
                    observed_max_drawdown_pct=rounded(self.drawdown * 100),
                    drawdown_complete=complete and mark is not None,
                    orders=self.counts["orders"], fills=self.counts["fills"],
                    fill_pct=rounded(Decimal(100) * self.counts["fills"] / self.counts["orders"])
                    if self.counts["orders"] else None,
                    open_positions=sorted(self.positions), pending=sorted(self.orders),
                    counts=dict(self.counts))


def rounded(value):
    return None if value is None else float(round(value, 4))


def replay(events, *, capital=10_000_000, stake=1_250_000,
           buy_bps=30, sell_bps=50, slip_bps=10, ttl=300, book_age=5, mark_age=60):
    capital, stake = number(capital), number(stake)
    buy_fee, sell_fee, buffer = (number(v, True) / BP for v in (buy_bps, sell_bps, slip_bps))
    if max(buy_fee, sell_fee, buffer) >= ONE or stake > capital:
        raise ValueError("invalid capital, stake, or cost settings")
    ttl, book_age, mark_age = (time_value(v) for v in (ttl, book_age, mark_age))
    if mark_age < book_age:
        raise ValueError("mark age must be at least book age")
    accounts = {key: Account(capital) for key in ("baseline", "with_review", "cash")}
    signals, reviewed, marks, counts = {}, set(), {}, Counter()
    latest_sell = {}
    incomplete = set()
    now = 0
    for e in events:
        ts = time_value(e["ts"])
        if ts < now:
            raise ValueError("events must be chronological, not reordered")
        now = ts
        for a in accounts.values():
            a.expire(ts)
        kind = e["type"]
        if kind == "signal":
            signal_id, pair, action = e["id"], symbol(e["pair"]), e["action"]
            if not isinstance(signal_id, str) or not signal_id or signal_id in signals:
                raise ValueError("invalid or duplicate signal ID")
            if action not in ("BUY", "SELL"):
                raise ValueError("only BUY/SELL are supported")
            limit = number(e["limit"]) if action == "BUY" else None
            signals[signal_id] = ts, pair, action, limit
            accounts["baseline"].submit(pair, ts, action, limit, stake, ttl, buy_fee)
            # Reviewer never prevents or delays an exit.
            if action == "SELL":
                latest_sell[pair] = ts
                accounts["with_review"].submit(pair, ts, action, limit, stake, ttl, buy_fee)
            counts["signals"] += 1
        elif kind == "review":
            signal_id = e["id"]
            if signal_id not in signals or signal_id in reviewed or type(e["allow"]) is not bool:
                raise ValueError("review references no prior unique signal or uses an invalid verdict")
            reviewed.add(signal_id)
            when, pair, action, limit = signals[signal_id]
            counts["reviews"] += 1
            if (action == "BUY" and e["allow"] and ts < when + ttl
                    and latest_sell.get(pair, 0) < when):
                accounts["with_review"].submit(pair, ts, action, limit, stake, when + ttl - ts, buy_fee)
        elif kind == "book":
            pair, book_ts = symbol(e["pair"]), time_value(e["book_ts"])
            bids, asks = levels(e["bids"], bids=True), levels(e["asks"])
            if book_ts > ts:
                raise ValueError("book timestamp is in the future")
            if ts - book_ts > book_age or not bids or not asks or bids[0][0] >= asks[0][0]:
                counts["unusable_books"] += 1
            elif pair in marks and book_ts <= marks[pair][0]:
                counts["duplicate_or_old_books"] += 1
            else:
                marks[pair] = book_ts, bids
                counts["usable_books"] += 1
                for name in ("baseline", "with_review"):
                    accounts[name].on_book(pair, ts, book_ts, bids, asks, buy_fee, sell_fee, buffer)
        else:
            raise ValueError(f"unknown event type: {kind}")
        for name, account in accounts.items():
            if account.mark(marks, now, mark_age, sell_fee, buffer) is None:
                incomplete.add(name)
    if not now:
        raise ValueError("no input events")
    return dict(mode="offline_paper", data=dict(counts), last_ts=now,
                coverage="book_observed" if counts["usable_books"] else "no_execution_evidence",
                parameters=dict(capital=rounded(capital), stake=rounded(stake), buy_bps=buy_bps,
                                sell_bps=sell_bps, slip_bps=slip_bps, ttl=ttl,
                                book_age=book_age, mark_age=mark_age),
                scenarios={name: account.report(marks, now, mark_age, sell_fee, buffer,
                                                 name not in incomplete)
                           for name, account in accounts.items()})


def candle_diagnostics(rows):
    """Checks historical coverage only; never fabricates orders from OHLC."""
    counts, last, gaps = Counter(), {}, Counter()
    for e in rows:
        pair, close_ts = symbol(e["pair"]), time_value(e["close_ts"])
        tf = time_value(e["interval_sec"])
        prices = [number(e[k]) for k in ("open", "high", "low", "close")]
        o, h, low, c = prices
        if h < max(o, c) or low > min(o, c):
            raise ValueError("invalid OHLC")
        key = (pair, tf)
        if key in last:
            diff = close_ts - last[key]
            if diff <= 0 or diff % tf:
                raise ValueError("invalid candle spacing")
            gaps[key] += diff // tf - 1
        counts[key] += 1
        last[key] = close_ts
    if not counts:
        raise ValueError("no candles")
    return dict(mode="candles_only", execution_tested=False,
                series=[dict(pair=pair, interval_sec=tf, candles=n, missing_between=gaps[(pair, tf)])
                        for (pair, tf), n in sorted(counts.items())])


def chart_signals(rows):
    """Replay only the bot's pure chart observer on already closed candles."""
    from bisect import bisect_right

    from advanced_crypto_bot.signals.chart_patterns import Bar, analyze

    rows = list(rows)
    coverage = candle_diagnostics(rows)
    by_pair = {}
    for row in rows:
        if row["interval_sec"] != 900 or row["close_ts"] % 900:
            raise ValueError("chart signals require 15-minute candles aligned to UTC")
        b = Bar(row["close_ts"] - 900, *(float(row[k]) for k in ("open", "high", "low", "close")),
                float(number(row["volume"], allow_zero=True)))
        by_pair.setdefault(row["pair"], []).append(b)
    result = {}
    for pair, bars in sorted(by_pair.items()):
        hour = []
        by_hour = {}
        for b in bars:
            by_hour.setdefault(b.ts // 3600 * 3600, []).append(b)
        for start, group in by_hour.items():
            if [b.ts - start for b in group] == [0, 900, 1800, 2700]:
                hour.append(Bar(start, group[0].o, max(b.h for b in group),
                                min(b.l for b in group), group[-1].c, sum(b.v for b in group)))
        ends = [b.ts + 3600 for b in hour]
        counts = Counter()
        candidates = Counter()
        last_seen = None
        for i, b in enumerate(bars):
            closed_at = b.ts + 900
            if last_seen is not None and b.ts != last_seen + 900:
                segment = i
            elif last_seen is None:
                segment = i
            last_seen = b.ts
            last_hour_idx = bisect_right(ends, closed_at)
            first_hour_idx = max(0, last_hour_idx - 100)
            for j in range(last_hour_idx - 1, first_hour_idx, -1):
                if ends[j] - ends[j - 1] != 3600:
                    first_hour_idx = j
                    break
            view = analyze(bars[max(segment, i - 80):i + 1], hour[first_hour_idx:last_hour_idx])
            counts[view["status"]] += 1
            if view["status"] == "CANDLE_CONFIRMED":
                direction = "up" if view["direction"] > 0 else "down"
                candidates[direction] += 1
        result[pair] = dict(states=dict(counts), confirmed_by_direction=dict(candidates),
                            complete_hourly_bars=len(hour))
    return dict(mode="historical_chart_signals", execution_tested=False, coverage=coverage["series"],
                pairs=result, warning="Chart observer only; not final AutoTrade signals or P&L.")


def input_rows(path):
    with open(path, encoding="utf-8-sig") as src:
        for no, line in enumerate(src, 1):
            if line.strip():
                try:
                    obj = json.loads(line, parse_float=Decimal)
                except ValueError as err:
                    raise ValueError(f"invalid JSON on line {no}") from err
                if not isinstance(obj, dict):
                    raise ValueError(f"expected JSON object on line {no}")
                yield obj


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    mode = cli.add_mutually_exclusive_group(required=True)
    mode.add_argument("--events", help="historical signal/review/order book JSONL")
    mode.add_argument("--candles", help="historical OHLC JSONL; coverage only")
    cli.add_argument("--chart-signals", action="store_true", help="with --candles: replay existing chart rules")
    cli.add_argument("--capital", type=int, default=10_000_000)
    cli.add_argument("--stake", type=int, default=1_250_000)
    cli.add_argument("--buy-bps", type=int, default=30)
    cli.add_argument("--sell-bps", type=int, default=50)
    cli.add_argument("--slip-bps", type=int, default=10)
    cli.add_argument("--ttl", type=int, default=300)
    cli.add_argument("--book-age", type=int, default=5)
    cli.add_argument("--mark-age", type=int, default=60)
    args = cli.parse_args()
    if args.chart_signals and not args.candles:
        cli.error("--chart-signals requires --candles")
    try:
        loader = chart_signals if args.chart_signals else candle_diagnostics
        result = loader(input_rows(args.candles)) if args.candles else replay(
            input_rows(args.events), capital=args.capital, stake=args.stake, buy_bps=args.buy_bps,
            sell_bps=args.sell_bps, slip_bps=args.slip_bps, ttl=args.ttl, book_age=args.book_age,
            mark_age=args.mark_age)
    except (OSError, ValueError, KeyError, TypeError, ArithmeticError) as err:
        cli.exit(2, f"Replay rejected: {err}\n")
    print(json.dumps(result, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
