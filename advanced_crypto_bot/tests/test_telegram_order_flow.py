import asyncio

import pytest

from signals import telegram_order_flow as flow

NOW = 1796983500


def tape(side="buy", large=False):
    other = "sell" if side == "buy" else "buy"
    rows = [{"tid": str(i), "date": NOW - 60 * (i + 1), "type": side if i % 3 else other,
             "price": "1000", "amount": "100" if large and i == 1 else "1"} for i in range(60)]
    return rows


@pytest.mark.parametrize(("side", "label"), [("buy", "STRONG_BUY"), ("sell", "STRONG_SELL")])
def test_confirm_both_directions(side, label):
    windows = flow.summarize(tape(side), NOW)
    assert flow.confirmation(windows, label) is None
    assert flow.confirmation(windows, "STRONG_SELL" if side == "buy" else "STRONG_BUY")


def test_dominant_print_held():
    assert flow.confirmation(flow.summarize(tape(large=True), NOW), "STRONG_BUY") == (
        "one trade dominates the confirming side")


def test_recent_buy_pressure_does_not_hide_hour_selling():
    rows = tape("sell")
    for row in rows[:14]:
        row["type"] = "buy"
    w = flow.summarize(rows, NOW)
    assert w[15].delta > 0 > w[60].delta
    assert flow.confirmation(w, "STRONG_BUY") == "15m and 60m do not confirm direction"


def test_incomplete_stale_and_duplicate_tape():
    rows = tape()
    assert flow.summarize(rows + [rows[0]], NOW) == flow.summarize(rows, NOW)
    for sample in (rows[:15], rows[6:]):
        with pytest.raises(ValueError):
            flow.summarize(sample, NOW)


def test_notification_summary_and_no_fetch_for_other_pairs(monkeypatch):
    calls = []

    def fetch(pair):
        calls.append(pair)
        return flow.summarize(tape(), NOW)

    monkeypatch.setattr(flow, "_fetch", fetch)
    allowed, summary = asyncio.run(flow.check_telegram_order_flow("XRP/IDR", "STRONG_BUY"))
    assert allowed and all(tag in summary for tag in ("5m:", "15m:", "60m:", "delta Rp"))
    assert asyncio.run(flow.check_telegram_order_flow("BTC/IDR", "STRONG_BUY")) == (True, "")
    assert asyncio.run(flow.check_telegram_order_flow("EDEN/IDR", "BUY")) == (False, "")
    assert calls == ["xrpidr"]


def test_api_failure_holds_automatic_alert(monkeypatch):
    def fetch(pair):
        raise flow.requests.Timeout

    monkeypatch.setattr(flow, "_fetch", fetch)
    assert asyncio.run(flow.check_telegram_order_flow("eden_idr", "STRONG_BUY")) == (False, "")

@pytest.mark.asyncio
async def test_autotrade_risk_path_does_not_wait_for_order_flow(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, Mock
    from autotrade import runtime

    gate_started = asyncio.Event()
    gate_release = asyncio.Event()
    gate_finished = asyncio.Event()

    async def gate(pair, recommendation):
        gate_started.set()
        await gate_release.wait()
        gate_finished.set()
        return False, ""

    monkeypatch.setattr(runtime, "check_automatic_signal_alert", gate)
    sender = AsyncMock()
    risk = Mock(return_value=(False, "test risk stop"))
    bot = SimpleNamespace(
        signal_notifications_enabled=True,
        is_trading=True,
        auto_trade_pairs={123: ["xrpidr"]},
        subscribers={123: ["xrpidr"]},
        last_ml_update={},
        auto_trade_interval_minutes=5,
        app=SimpleNamespace(bot=SimpleNamespace(send_message=sender)),
        risk_manager=SimpleNamespace(check_daily_loss_limit=risk),
        _telegram_loop=asyncio.get_running_loop(),
    )
    signal = {"pair": "xrpidr", "recommendation": "STRONG_BUY", "ml_confidence": 0.8, "price": 100}
    await asyncio.wait_for(runtime.check_trading_opportunity(bot, "xrpidr", signal=signal), timeout=2)
    risk.assert_called_once()
    await asyncio.wait_for(gate_started.wait(), timeout=2)
    assert not gate_finished.is_set()
    gate_release.set()
    await asyncio.wait_for(gate_finished.wait(), timeout=2)
    sender.assert_not_called()


@pytest.mark.asyncio
async def test_watched_alert_blocks_rejection_then_includes_confirmed_summary(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, Mock
    from autotrade import runtime

    gate = AsyncMock(side_effect=[(False, ""), (True, "\nORDER FLOW SUMMARY")])
    monkeypatch.setattr(runtime, "check_automatic_signal_alert", gate)
    monkeypatch.setattr(runtime.Config, "ADMIN_IDS", [123])
    post = Mock(return_value=SimpleNamespace(status_code=200, text="ok"))
    monkeypatch.setattr(runtime.requests, "post", post)
    bot = SimpleNamespace(
        signal_notifications_enabled=True,
        subscribers={123: ["xrpidr"]},
        _format_signal_message_html=Mock(return_value="STRONG BUY"),
        _last_signal_checks={},
        _notification_cooldown={},
    )
    signal = {"recommendation": "STRONG_BUY", "price": 100, "ml_confidence": 0.9}
    await runtime.monitor_strong_signal(bot, "xrpidr", signal)
    post.assert_not_called()
    assert not bot._notification_cooldown
    bot._last_signal_checks.clear()
    await runtime.monitor_strong_signal(bot, "xrpidr", signal)
    post.assert_called_once()
    assert post.call_args.kwargs["json"]["text"] == "STRONG BUY\nORDER FLOW SUMMARY"
