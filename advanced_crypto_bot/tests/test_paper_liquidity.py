import time
from contextlib import nullcontext
from unittest.mock import Mock

import pytest

from autotrade.runtime import _auto_promote_pair, _check_trading_opportunity_locked
from bot import AdvancedCryptoBot
from core.config import Config
from core.liquid_universe import LiquidUniverse, RankedPair, fetch_liquid_rank
from core.paper_liquidity import evaluate_book, measure_activity

NOW = 1_700_000_000


def tape(whale=False):
    rows = [{"id": i, "time": (NOW - i * 50) * 1000, "quoteQty": 1_000_000} for i in range(35)]
    if whale:
        rows[0]["quoteQty"] *= 80
    return rows


def book(bid=999, ask=1000, size=4000):
    return {"bids": [[bid, size]], "asks": [[ask, size]]}


def test_tape_requires_sustained_activity_and_ignores_duplicates():
    rows = tape()
    activity = measure_activity(rows + rows, NOW)
    assert activity.qualifies()
    assert activity.recent_trades == 18
    assert activity.hour_trades == 35
    assert activity.hour_idr == 35_000_000
    assert not measure_activity(tape(whale=True), NOW).qualifies()
    for row in rows:
        row["time"] = NOW * 1000
    assert not measure_activity(rows, NOW).qualifies()


@pytest.mark.parametrize("order_book,amount,reason", [
    (book(), 1250, "ok"),
    (book(size=1000), 1250, "insufficient_two_sided_depth"),
    ({"bids": [[999, 100]], "asks": [[1000, 10000]]}, 1250, "insufficient_two_sided_depth"),
    (book(990), 1250, "wide_spread"),
    ({"bids": [[999, 25], [980, 4000]], "asks": [[1000, 4000]]}, 1250, "round_trip_too_expensive"),
    ({"bids": [[999, float("nan")]], "asks": [[1000, 4000]]}, 1250, "book_invalid"),
])
def test_full_size_two_sided_cost(order_book, amount, reason):
    assert evaluate_book(order_book, amount=amount).reason == reason


def test_paper_rank_is_capped_and_orders_on_round_trip_not_volume_or_price_move():
    tickers = [dict(pair=f"p{i}idr", volume=1e9 + i, change=i * 17) for i in range(12)]
    def get(url, params, timeout):
        symbol = params["symbol"]
        idx = int(symbol[1:-3])
        if url.endswith("/trades"):
            return Mock(status_code=200, json=Mock(return_value=tape(whale=idx == 11)))
        return Mock(status_code=200, json=Mock(return_value=book(bid=999.9 - idx * .2)))
    rank = fetch_liquid_rank(lambda: tickers, lambda: nullcontext(Mock(get=get)), lambda: NOW, paper=True)
    assert [row.pair for row in rank] == [f"p{i}idr" for i in range(8)]


def test_valid_refresh_with_no_qualifying_pairs_returns_empty():
    def get(url, params, timeout):
        assert url.endswith("/trades")
        return Mock(status_code=200, json=Mock(return_value=[]))
    rank = fetch_liquid_rank(lambda: [dict(pair="btcidr", volume=1e9)],
                             lambda: nullcontext(Mock(get=get)), lambda: NOW, paper=True)
    assert rank == ()


def test_signal_cannot_add_outside_pair(monkeypatch):
    monkeypatch.setattr(Config, "AUTO_TRADE_DRY_RUN", True)
    bot = Mock(_liquid_universe=LiquidUniverse(), auto_trade_pairs={7: []}, subscribers={7: []})
    _auto_promote_pair(bot, "outsideridr")
    assert not bot.auto_trade_pairs[7]


@pytest.mark.asyncio
async def test_buy_downgraded_to_hold_cannot_reach_entry(monkeypatch):
    monkeypatch.setattr(Config, "AUTO_TRADE_DRY_RUN", True)
    bot = Mock(_liquid_universe=LiquidUniverse(), subscribers={7: []}, last_ml_update={},
               _runtime_state_lock=nullcontext())
    bot.db.get_open_trades.return_value = []
    await _check_trading_opportunity_locked(bot, "btcidr", "btcidr",
                                           {"pre_sr_recommendation": "STRONG_BUY", "recommendation": "HOLD"})
    bot.indodax.get_ticker.assert_not_called()
    bot.db.add_trade.assert_not_called()


@pytest.mark.asyncio
async def test_pending_keeps_monitoring_but_cannot_fill_outside_current_rank(monkeypatch):
    monkeypatch.setattr(Config, "AUTO_TRADE_DRY_RUN", True)
    universe = LiquidUniverse()
    universe.paper_rank = True
    universe.snapshot = (time.monotonic(), (RankedPair("ethidr", 1e9, 20),))
    from datetime import datetime
    pending = dict(id=1, order_id="DRY-123456", pair="btcidr", limit_price=100,
                   amount=1000, placed_at=datetime.now(), trade_id=None, user_id=1)
    bot = Mock(_liquid_universe=universe, price_data={})
    bot.db.get_pending_orders.return_value = [pending]
    bot.indodax.get_ticker.return_value = {"sell": 99}
    await AdvancedCryptoBot.check_pending_orders(bot)
    bot.db.add_trade.assert_not_called()
    bot.db.update_pending_order_filled.assert_not_called()
    bot.db.update_pending_order_cancelled.assert_not_called()


def test_limit_guard_checks_each_buffered_ask_not_just_average():
    depth = {"bids": [[99800, 10]], "asks": [[99900, 0.9], [100500, 10]]}
    assert evaluate_book(depth, amount=1).allowed
    assert not evaluate_book(depth, amount=1, buy_limit=100000).allowed
    checked = evaluate_book(depth, amount=0.9, buy_limit=100000)
    assert checked.allowed and checked.buy_vwap == 99900
