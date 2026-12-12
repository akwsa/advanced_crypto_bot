import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock, patch

from autotrade.price_monitor import PriceMonitor
from autotrade.runtime import execute_auto_sell


class TestPaperSellGrace(unittest.IsolatedAsyncioTestCase):
    NOW = datetime(2026, 12, 12, 3, 0, tzinfo=timezone.utc)

    def make_bot(self, *, age=120, bid=99, source="auto", paper=True):
        trade = dict(
            id=11, user_id=7, pair="testidr", status="OPEN", type="BUY",
            price=100, amount=10, fee=0, signal_source=source,
            opened_at=(self.NOW - timedelta(seconds=age)).strftime("%Y-%m-%d %H:%M:%S"),
            notes="[DRY RUN] sample" if paper else "live sample",
        )
        db = SimpleNamespace(get_open_trades=Mock(return_value=[trade]),
                             get_trade=Mock(return_value=trade), close_trade=Mock(return_value=True))
        monitor = PriceMonitor(db)
        monitor.set_price_level(7, 11, "testidr", 100, 95, 105, 110, 10)
        exchange = SimpleNamespace(get_ticker=Mock(return_value={"bid": bid}),
                                   create_order=Mock(side_effect=AssertionError("unexpected live order")))
        return SimpleNamespace(db=db, price_monitor=monitor, indodax=exchange), trade

    async def sell(self, bot, *, rec="SELL", price=99):
        with patch("autotrade.runtime.datetime", wraps=datetime) as clock, \
             patch("autotrade.runtime.Config.TRADING_FEE_RATE", 0), \
             patch("autotrade.runtime.Config.DRYRUN_SLIPPAGE_PCT", 0):
            clock.now.return_value = self.NOW
            return await execute_auto_sell(bot, "testidr", {"recommendation": rec}, price, 7, True)

    async def test_loss_sell_waits_but_stop_monitor_can_exit(self):
        bot, _ = self.make_bot(age=599)
        self.assertEqual(await self.sell(bot), set())
        self.assertEqual(await self.sell(bot), set())
        bot.db.close_trade.assert_not_called()
        self.assertIn("7_11", bot.price_monitor.price_levels)
        with patch("autotrade.price_monitor.Config.AUTO_TRADE_DRY_RUN", True):
            await bot.price_monitor.check_price_levels("testidr", 94)
        self.assertEqual(bot.db.close_trade.call_args.kwargs["reason"], "STOP_LOSS")
        bot.indodax.create_order.assert_not_called()

    async def test_expiry_does_not_restart(self):
        bot, _ = self.make_bot(age=600)
        self.assertEqual(await self.sell(bot), {11})

    async def test_strong_sell_profit_and_risk_bypass(self):
        for rec, bid, last, trail in [
            ("STRONG_SELL", 99, 99, None), ("SELL", 101, 101, None),
            ("SELL", 95, 99, None), ("SELL", 99, 95, None),
            ("SELL", 99, 99, 99),
        ]:
            with self.subTest(rec=rec, bid=bid, last=last, trail=trail):
                bot, _ = self.make_bot(bid=bid)
                if trail:
                    bot.price_monitor.trailing_stops["7_11"].update(
                        is_active=True, trailing_stop_price=trail
                    )
                self.assertEqual(await self.sell(bot, rec=rec, price=last), {11})
                bot.indodax.create_order.assert_not_called()

    async def test_missing_risk_monitor_or_timestamp_does_not_delay(self):
        for field in ("stop_loss", "opened_at", "future", "manual", "stale"):
            with self.subTest(field=field):
                bot, trade = self.make_bot(age=-5 if field == "future" else 120,
                                           source="manual_dryrun" if field == "manual" else "auto")
                if field == "stop_loss":
                    del bot.price_monitor.price_levels["7_11"]["stop_loss"]
                elif field == "opened_at":
                    trade["opened_at"] = None
                elif field == "stale":
                    bot.indodax.get_ticker.return_value = None
                self.assertEqual(await self.sell(bot), {11})

    async def test_paper_sell_never_touches_live_position(self):
        bot, _ = self.make_bot(paper=False)
        self.assertEqual(await self.sell(bot), set())
        bot.db.close_trade.assert_not_called()
        bot.indodax.create_order.assert_not_called()
