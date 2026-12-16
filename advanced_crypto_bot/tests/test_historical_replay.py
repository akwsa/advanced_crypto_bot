import unittest
from decimal import Decimal
from advanced_crypto_bot.scripts.historical_replay import candle_diagnostics, replay, walk
from advanced_crypto_bot.autotrade.paper_fill_guard import buy_within_limit

T = 1000000
PAIR = "BTCIDR"


def sig(ts=T, action="BUY", tag="1", limit=100000):
    return dict(type="signal", ts=ts, pair=PAIR, action=action, id=tag, limit=limit)


def book(ts=T+1, ask=100000, bid=99900, amount=100, book_ts=None):
    return dict(type="book", ts=ts, book_ts=ts if book_ts is None else book_ts,
                pair=PAIR, asks=[[ask, amount]], bids=[[bid, amount]])


def rv(ts=T, allow=True):
    return dict(type="review", ts=ts, id="1", allow=allow)


def run(events, **kwargs):
    return replay(events, capital=1000000, stake=100000, slip_bps=0, **kwargs)


class HistoricalReplayTest(unittest.TestCase):
    def test_over_limit_never_fills(self):
        r = run([sig(), rv(), book(ask=100500)])
        self.assertEqual(r["scenarios"]["baseline"]["fills"], 0)
        self.assertEqual(r["scenarios"]["baseline"]["pending"], [PAIR])

    def test_at_limit_with_depth_fills(self):
        r = run([sig(), rv(), book()])
        self.assertEqual(r["scenarios"]["baseline"]["fills"], 1)
        self.assertEqual(r["scenarios"]["with_review"]["fills"], 1)

    def test_small_depth_no_full_fill(self):
        r = run([sig(), book(amount=0.01)])
        self.assertEqual(r["scenarios"]["baseline"]["fills"], 0)

    def test_vwap_does_not_hide_over_limit_level(self):
        levels = [(Decimal("99000"), Decimal("0.6")), (Decimal("100500"), Decimal("0.4"))]
        self.assertIsNone(walk(levels, Decimal(1), Decimal(0), buy=True, limit=Decimal(100000)))

    def test_buffer_respects_limit(self):
        r = replay([sig(), book()], capital=1000000, stake=100000, slip_bps=10)
        self.assertEqual(r["scenarios"]["baseline"]["fills"], 0)

    def test_same_time_prior_book_and_stale_book_do_not_fill(self):
        r = run([book(ts=T), sig(), book(ts=T+2, book_ts=T), book(ts=T+20, book_ts=T+1)])
        self.assertEqual(r["scenarios"]["baseline"]["fills"], 0)

    def test_future_book_rejected(self):
        with self.assertRaises(ValueError):
            run([sig(), book(book_ts=T+2)])

    def test_late_review_cannot_replay_past_fill(self):
        r = run([sig(), book(), rv(T+2), book(T+3, ask=100500)])
        self.assertEqual(r["scenarios"]["baseline"]["fills"], 1)
        self.assertEqual(r["scenarios"]["with_review"]["fills"], 0)

    def test_old_buy_review_does_not_reopen_after_sell(self):
        r = run([sig(), sig(T+1,"SELL","2"), rv(T+2), book(T+3)])
        self.assertEqual(r["scenarios"]["baseline"]["fills"], 0)
        self.assertEqual(r["scenarios"]["with_review"]["orders"], 0)

    def test_blocked_review_and_cash_benchmark(self):
        r = run([sig(), rv(allow=False), book()])
        self.assertEqual(r["scenarios"]["with_review"]["fills"], 0)
        self.assertEqual(r["scenarios"]["cash"]["net_pnl_idr"], 0)

    def test_trades_after_expiry_not_filled(self):
        r = run([sig(), book(ts=T+5)], ttl=5)
        self.assertEqual(r["scenarios"]["baseline"]["counts"]["expired"], 1)

    def test_out_of_order_and_duplicate_review_rejected(self):
        for rows in ([sig(T+1), book(T)], [sig(), rv(), rv()]):
            with self.assertRaises(ValueError):
                run(rows)

    def test_sell_exit_no_review_and_fees(self):
        r = run([sig(), rv(), book(), sig(T+2,"SELL","2"), book(T+3,ask=101100,bid=101000)])
        b = r["scenarios"]["baseline"]
        self.assertEqual(b["counts"]["sell_fills"], 1)
        self.assertEqual(b["realized_pnl_idr"], r["scenarios"]["with_review"]["realized_pnl_idr"])
        self.assertGreater(b["realized_pnl_idr"], 0)
        self.assertLess(b["realized_pnl_idr"], 1000)

    def test_sell_cancels_pending_entry(self):
        r = run([sig(), sig(T+1,"SELL","2"), book(T+2)])
        self.assertEqual(r["scenarios"]["baseline"]["fills"], 0)
        self.assertEqual(r["scenarios"]["baseline"]["counts"]["cancelled_by_sell_signal"], 1)

    def test_unpriced_open_positions_are_not_marked_at_cost(self):
        r = run([sig(), book(), sig(T+500,"BUY","2")])
        self.assertIsNone(r["scenarios"]["baseline"]["net_pnl_idr"])
        self.assertFalse(r["scenarios"]["baseline"]["drawdown_complete"])

    def test_no_execution_from_candles(self):
        row = dict(pair=PAIR, close_ts=T, interval_sec=60, open=100, high=102, low=99, close=101)
        report = candle_diagnostics([row, dict(row, close_ts=T+120)])
        self.assertFalse(report["execution_tested"])
        self.assertEqual(report["series"][0]["missing_between"], 1)

    def test_no_book_is_labeled(self):
        self.assertEqual(run([sig()])["coverage"], "no_execution_evidence")

    def test_guard(self):
        for bad in (float("nan"), float("inf"), -1, None, 100500):
            self.assertFalse(buy_within_limit(bad, 100000))
        self.assertTrue(buy_within_limit(100000, 100000))


if __name__ == "__main__":
    unittest.main()
