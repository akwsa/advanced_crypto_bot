from unittest.mock import AsyncMock, Mock
import pytest
from autotrade.paper_quick_exit import evaluate_paper_exit
from autotrade.price_monitor import PriceMonitor
from core.config import Config

NOW=100
def trade(**kw):
    return dict(dict(id=12, user_id=7, status="OPEN", type="BUY", pair="xrpidr",
                     price=1000, amount=100, original_total=100000, fee=300,
                     notes="[DRY RUN]"), **kw)
def book(**kw):
    return dict(dict(pair="xrpidr", timestamp=NOW,
                     bids=[[1014,50],[1013,500]], asks=[[1015,100]]), **kw)

def test_executable_net_after_fees_and_buffer_uses_bid_vwap():
    out=evaluate_paper_exit(trade(),book(),NOW,0.003)
    assert out.reason=="eligible"
    assert out.fill_price==pytest.approx(1013.5*0.999)
    assert 0.002<out.net_fraction<0.01

@pytest.mark.parametrize("data,reason",[
    (book(timestamp=NOW-6),"book_stale"),
    (book(asks=[[1020,100]]),"spread"),
    (book(bids=[[1014,50],[1000,500]]),"depth"),
    (book(bids=[[1006,500]], asks=[[1007,500]]),"net_below_floor"),
    (book(bids=[[float('nan'),500]]),"invalid_data"),
    (book(pair='edenidr'),"book_missing"),
    (None,"book_missing"),
])
def test_unsafe_quotes_are_rejected(data,reason):
    assert evaluate_paper_exit(trade(),data,NOW,0.003).reason==reason

def test_below_pro_min_size():
    assert evaluate_paper_exit(trade(amount=20),book(),NOW,0.003).reason=="below_pro_size"

@pytest.mark.asyncio
@pytest.mark.parametrize("dry,notes,paused,writes",[(True,"[DRY RUN]",False,True),(False,"[DRY RUN]",False,False),
 (True,"real",False,False),(True,"[DRY RUN]",True,False)])
async def test_price_monitor_cannot_route_quick_exit_to_real_or_pause(monkeypatch,dry,notes,paused,writes):
    monkeypatch.setattr(Config,"AUTO_TRADE_DRY_RUN",dry)
    monkeypatch.setattr("autotrade.price_monitor.time.time",lambda:NOW)
    db=Mock()
    db.get_trade.return_value=trade(notes=notes)
    db.get_trading_hold.return_value=(paused,None)
    fetch=AsyncMock(return_value=book())
    p=PriceMonitor(db,orderbook=fetch)
    p.set_price_level(7,12,"xrpidr",1000,900,1040,1080,100)
    p._send_notification=AsyncMock()
    await p.check_price_levels("xrpidr",1014)
    assert db.close_trade.called is writes
    assert fetch.called is writes
    if writes:
        assert db.close_trade.call_args.kwargs['expected_paper_amount']==100
        assert db.close_trade.call_args.kwargs['pnl']>0
        p._send_notification.assert_awaited_once()


@pytest.mark.parametrize("guard", ["valid","real","paused","amount_changed","no_ledger","hold"])
def test_sqlite_paper_exit_guard_and_ledger(tmp_path,guard):
    from core.database import Database
    db=Database(str(tmp_path/"net-exit.sqlite"))
    try:
        db.add_user(7,"paper","Paper")
        db.set_auto_trade_mode(guard!="real")
        if guard!="no_ledger":
            db.start_clean_paper_ledger(7)
        if guard=="paused":
            db.set_operator_trading_pause(True)
        if guard=="hold":
            db.hold_drawdown_for_user(7,True)
        trade_id=db.add_trade(7,"xrpidr","BUY",1000,100,100000,300,"auto",0.7,notes="[DRY RUN]")
        r=evaluate_paper_exit(trade(),book(),NOW,0.003)
        expected=100 if guard!="amount_changed" else 101
        did_close=db.close_trade(trade_id,sell_price=r.fill_price,sell_amount=r.amount,pnl=r.net,expected_paper_amount=expected)
        assert did_close is (guard=="valid")
        if did_close:
            assert db.get_trade(trade_id)["status"]=="CLOSED"
            assert db.get_paper_drawdown_snapshot(7)[0]["realized_pnl"]==pytest.approx(r.net)
            assert not db.close_trade(trade_id,sell_price=r.fill_price,sell_amount=r.amount,pnl=r.net,expected_paper_amount=100)
        else:
            assert db.get_trade(trade_id)["status"]=="OPEN"
    finally:
        db.close()
