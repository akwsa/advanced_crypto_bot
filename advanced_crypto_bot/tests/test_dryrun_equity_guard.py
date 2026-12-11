import sqlite3
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from datetime import datetime, timedelta

import pytest
from bot import AdvancedCryptoBot
from core.config import Config
from core.database import Database
from autotrade.paper_equity import is_paper_trade, PaperLedgerNeedsReview


@pytest.fixture
def setup_guard(tmp_path, monkeypatch):
    monkeypatch.setattr(Config, "AUTO_TRADE_DRY_RUN", True)
    monkeypatch.setattr(Config, "INITIAL_BALANCE", 10_000_000)
    monkeypatch.setattr(Config, "TRADING_FEE_RATE", 0)
    monkeypatch.setattr(Config, "MAX_DRAWDOWN_PCT", .10)
    monkeypatch.setattr(Config, "ADMIN_IDS", [])
    db = Database(str(tmp_path/"paper.sqlite"))
    db.add_user(7, "first", "Paper")
    bot = AdvancedCryptoBot.__new__(AdvancedCryptoBot)
    bot.db = db
    bot.is_trading = True
    bot.price_data = {}
    bot.indodax = SimpleNamespace(get_ticker=Mock(return_value={"last": 100}))
    yield bot, db
    db.close()


def paper_trade(db, *, amount=43643.27, price=100.0, fee=0.0):
    return db.add_trade(7, "xrpidr", "BUY", price, amount, price*amount, fee, "auto", .7,
                        notes="[DRY RUN] test paper position")


def test_reregister_preserves_account_balance_and_legacy_peak(setup_guard):
    _, db = setup_guard
    db.update_balance(7, 9_000_000)
    db.set_equity_peak(7, 14_364_327)
    for _ in range(10):
        db.add_user(7, "new_name", "Changed")
    assert db.get_recorded_balance(7) == 9_000_000
    assert db.get_equity_peak(7) == 14_364_327


def test_open_and_close_same_price_does_not_create_false_30_percent_alarm(setup_guard):
    bot, db = setup_guard
    assert bot._check_max_drawdown(7)[0]
    for _ in range(3):
        trade = paper_trade(db)
        assert bot._equity_and_peak(7) == (10_000_000, 10_000_000)
        assert db.close_trade(trade, sell_price=100)
        assert bot._check_max_drawdown(7)[0]
    assert bot.is_trading is True


def test_legacy_is_held_without_overwriting_stored_peak(setup_guard):
    bot, db = setup_guard
    db.set_equity_peak(7, 14_364_327)
    assert bot._check_max_drawdown(7) == (False, "Legacy DryRun ledger needs reconciliation; peak preserved")
    assert db.get_equity_peak(7) == 14_364_327
    assert db.get_paper_drawdown_snapshot(7) is None


def test_price_failure_recovers_without_clearing_real_halt(setup_guard):
    bot, db = setup_guard
    assert bot._check_max_drawdown(7)[0]
    paper_trade(db, amount=20_000)
    bot.price_data["xrpidr"] = {"last": 1, "timestamp": datetime.now()-timedelta(minutes=10)}
    bot.indodax.get_ticker.side_effect = TimeoutError
    assert not bot._check_max_drawdown(7)[0]
    assert db.get_trading_hold() == (False, None)
    bot.indodax.get_ticker.side_effect = None
    assert bot._check_max_drawdown(7)[0]
    bot.indodax.get_ticker.return_value = {"last": 40}
    assert not bot._check_max_drawdown(7)[0]
    assert db.get_trading_hold() == (False, 7)
    bot.indodax.get_ticker.return_value = {"last": 100}
    assert not bot._check_max_drawdown(7)[0]


def test_missing_user_does_not_invent_paper_seed(setup_guard):
    bot, db = setup_guard
    assert not bot._check_max_drawdown(999)[0]
    assert db.get_paper_drawdown_snapshot(999) is None


def test_paper_partial_full_close_fee_and_retention_do_not_double_count(setup_guard, monkeypatch):
    bot, db = setup_guard
    monkeypatch.setattr(Config, "TRADING_FEE_RATE", .01)
    assert bot._check_max_drawdown(7)[0]
    trade = paper_trade(db, amount=1000, fee=1000)
    bot.indodax.get_ticker.return_value = {"last": 110}
    assert db.close_trade(trade, sell_price=110, sell_amount=500)
    state, rows = db.get_paper_drawdown_snapshot(7)
    assert state["realized_pnl"] == 3950
    assert len(rows) == 1
    assert bot._equity_and_peak(7)[0] == 10_008_450
    assert db.close_trade(trade, sell_price=110)
    assert not db.close_trade(trade, sell_price=110, sell_amount=500)
    assert bot._equity_and_peak(7)[0] == 10_007_900
    with sqlite3.connect(db.db_path) as c:
        c.execute("DELETE FROM trades WHERE id = ?", (trade,))
    assert bot._equity_and_peak(7)[0] == 10_007_900


def test_indodax_imports_are_not_paper_equity(setup_guard):
    bot, db = setup_guard
    assert bot._check_max_drawdown(7)[0]
    db.add_trade(7, "xrpidr", "BUY", 100, 50_000, 5_000_000, 0, "INDODAX", 0)
    assert bot._equity_and_peak(7)[0] == 10_000_000


@pytest.mark.asyncio
async def test_drawdown_reset_only_owner_and_does_not_restart(setup_guard, monkeypatch):
    bot, db = setup_guard
    monkeypatch.setattr(Config, "ADMIN_IDS", [7, 8])
    assert bot._check_max_drawdown(7)[0]
    db.hold_drawdown_for_user(7, True)
    for uid in (8,7):
        update = SimpleNamespace(effective_user=SimpleNamespace(id=uid),message=SimpleNamespace(reply_text=AsyncMock()))
        await bot.cmd_reset_drawdown(update, None)
        if uid == 8:
            assert db.get_trading_hold() == (False,7)
    assert db.get_trading_hold() == (True,None)
    assert not bot.is_trading


@pytest.mark.asyncio
async def test_sync_dryrun_denied_before_private_api(setup_guard, monkeypatch):
    bot, _ = setup_guard
    monkeypatch.setattr(Config, "ADMIN_IDS", [7])
    bot._send_message = AsyncMock()
    await bot.sync_trades(SimpleNamespace(effective_user=SimpleNamespace(id=7)),None)
    assert "diblokir" in bot._send_message.await_args.args[2]


def test_persisted_halt_survives_restart(setup_guard, monkeypatch):
    bot, db = setup_guard
    bot._save_auto_trade_mode = Mock()
    db.set_operator_trading_pause(True)
    bot._enable_startup_dryrun_autotrade()
    assert not bot.is_trading
    db.set_operator_trading_pause(False)
    db.hold_drawdown_for_user(7, True)
    bot._enable_startup_dryrun_autotrade()
    assert not bot.is_trading


def test_paper_tags_do_not_confuse_real_auto_and_private_sync():
    assert is_paper_trade({"signal_source":"manual_dryrun"})
    assert is_paper_trade({"signal_source":"auto","notes":"[DRY RUN] fill"})
    assert not is_paper_trade({"signal_source":"auto","notes":"Filled order_id: 7"})
    assert not is_paper_trade({"signal_source":"INDODAX"})


def test_daily_profit_is_not_mistaken_for_daily_loss(setup_guard):
    from autotrade.risk_manager import RiskManager
    bot, db = setup_guard
    db.get_performance = Mock(return_value=[{"total_profit_loss": 800_000}])
    rm = RiskManager(db)
    assert rm.check_daily_loss_limit(7)[0]
    db.get_performance.return_value = [{"total_profit_loss": -800_000}]
    assert not rm.check_daily_loss_limit(7)[0]


@pytest.mark.asyncio
async def test_paper_emergency_closes_only_paper_with_correct_pnl(setup_guard, monkeypatch):
    bot, db = setup_guard
    assert bot._check_max_drawdown(7)[0]
    trade = paper_trade(db, amount=1000)
    real = db.add_trade(7, "xrpidr", "BUY", 100, 1000, 100_000, 0, "INDODAX", 0)
    bot.indodax.get_ticker.return_value = {"last": 90}
    bot.indodax.create_order = Mock(side_effect=AssertionError("no real order"))
    bot.app = SimpleNamespace(bot=SimpleNamespace(send_message=AsyncMock()))
    bot.price_monitor = SimpleNamespace(remove_price_level=Mock())
    bot.signal_queue = SimpleNamespace(is_available=Mock(return_value=False))
    monkeypatch.setattr(Config, "ADMIN_IDS", [7])
    update = SimpleNamespace(effective_user=SimpleNamespace(id=7), message=SimpleNamespace(reply_text=AsyncMock()))
    await bot.emergency_stop(update, None)
    assert db.get_trade(trade)["profit_loss"] == -10_000
    assert db.get_trade(real)["status"] == "OPEN"
    assert db.get_trading_hold() == (True, None)
    bot.indodax.create_order.assert_not_called()


@pytest.mark.asyncio
async def test_live_emergency_path_does_not_submit_an_untracked_order(setup_guard, monkeypatch):
    bot, db = setup_guard
    monkeypatch.setattr(Config, "AUTO_TRADE_DRY_RUN", False)
    monkeypatch.setattr(Config, "ADMIN_IDS", [7])
    bot.indodax.create_order = Mock(side_effect=AssertionError("no real order"))
    update = SimpleNamespace(effective_user=SimpleNamespace(id=7), message=SimpleNamespace(reply_text=AsyncMock()))
    await bot.emergency_stop(update, None)
    assert db.get_trading_hold() == (True, None)
    bot.indodax.create_order.assert_not_called()


@pytest.mark.asyncio
async def test_real_scalper_reset_blocks_if_exchange_response_is_unverified(monkeypatch):
    from scalper.scalper_module import ScalperModule
    fake = SimpleNamespace(
        _is_admin=lambda uid: True, is_real_trading=True, active_positions={"xrpidr": {}},
        indodax=SimpleNamespace(get_open_orders=Mock(side_effect=RuntimeError("unverified"))),
        _reset_position_state=Mock(),
    )
    message = SimpleNamespace(reply_text=AsyncMock())
    user = SimpleNamespace(id=7)
    await ScalperModule.cmd_reset(fake, SimpleNamespace(effective_user=user, effective_message=message),
                                  SimpleNamespace(args=["confirm"]))
    fake._reset_position_state.assert_not_called()
    assert "belum bisa diverifikasi" in message.reply_text.await_args.args[0]


def test_legacy_audit_does_not_mutate_database(setup_guard):
    from scripts.audit_dryrun_equity import inspect
    _, db = setup_guard
    db.set_equity_peak(7, 14_364_327)
    paper_trade(db)
    records = inspect(db.db_path, 7)
    assert records["legacy_peak"]["equity_peak"] == 14_364_327
    assert records["active_paper_epoch"] is None
    assert records["retained_paper_notional"] == pytest.approx(4_364_327)
    assert db.get_paper_drawdown_snapshot(7) is None


def test_real_hold_cannot_be_reset_as_paper(setup_guard):
    bot, db = setup_guard
    assert bot._check_max_drawdown(7)[0]
    db.hold_drawdown_for_user(7, False)
    assert not db.confirm_paper_drawdown_reset(7, 9_000_000)
    assert db.get_trading_hold() == (False, 7)
    assert db.get_paper_drawdown_snapshot(7)[0]["equity_peak"] == 10_000_000
