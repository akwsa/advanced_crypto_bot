import threading
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pandas as pd
import pytest

from bot import AdvancedCryptoBot
from core.config import Config
from core.database import Database
from core.liquid_universe import LiquidUniverse, RankedPair, fetch_liquid_rank, trade_count, monitored_pairs
from signals.telegram_alert_policy import AlertHistory
from workers.price_poller import PricePoller

NOW=1700000000

def test_trade_count_measures_activity_in_window_and_deduplicates():
    rows=[{"id":1,"time":NOW*1000},{"id":1,"time":NOW*1000},
          {"id":2,"time":(NOW-901)*1000},{"id":3,"time":(NOW+10)*1000}]
    assert trade_count(rows,NOW)==1

def test_rank_excludes_low_volume_and_orders_by_recent_count():
    tickers=[dict(pair="BTC_IDR",volume=1e9),dict(pair="XRp/IDR",volume=8e8),
             dict(pair="memeidr",volume=1e5),dict(pair="ethidr",volume=9e8)]
    calls=[]
    session=Mock()
    manager=Mock()
    manager.__enter__=Mock(return_value=session)
    manager.__exit__=Mock()
    def get(url,params,timeout):
        symbol=params["symbol"]
        calls.append(symbol)
        n={"BTCIDR":11,"XRPIDR":50,"ETHIDR":2}[symbol]
        return Mock(status_code=200, json=Mock(return_value=[dict(id=i,time=NOW*1000) for i in range(n)]))
    session.get.side_effect=get
    result=fetch_liquid_rank(lambda:tickers,lambda:manager,lambda:NOW)
    assert [r.pair for r in result]==["xrpidr","btcidr"]
    assert "MEMEIDR" not in calls

def test_stale_rank_blocks_new_buy_but_not_protection():
    u=LiquidUniverse()
    u.snapshot=(50,(RankedPair("xrpidr",1e9,20),))
    assert monitored_pairs(u.current(61),{"oldidr","pendingidr"})=={"xrpidr","oldidr","pendingidr"}
    assert monitored_pairs(u.current(951),{"oldidr","pendingidr"})=={"oldidr","pendingidr"}

@pytest.mark.asyncio
async def test_rotation_keeps_open_and_pending_pairs_in_autotrade():
    bot=AdvancedCryptoBot.__new__(AdvancedCryptoBot)
    bot._liquid_universe=LiquidUniverse()
    bot._refresh_liquid_universe=AsyncMock(return_value=(RankedPair("xrpidr",1e9,15),))
    bot.db=Mock()
    bot.db.get_exposure_pairs.return_value={"old_idr","PENDING/IDR"}
    bot.db.get_watchlist.return_value=["oldidr","dropidr"]
    bot.indodax=Mock()
    bot.is_trading=True
    bot.subscribers={}
    bot.auto_trade_pairs={}
    out=await bot._refresh_watchlist_from_top_volume(7)
    assert out["error"] is None
    assert out["top_pairs"]==["xrpidr"]
    assert bot.auto_trade_pairs[7]==["xrpidr","oldidr","pendingidr"]
    bot.db.bulk_upsert_watchlist.assert_called_once_with(7,["xrpidr","oldidr","pendingidr"])
    bot._refresh_liquid_universe.side_effect=ValueError("bad feed")
    bad=await bot._refresh_watchlist_from_top_volume(7)
    assert bad["error"]
    assert bot.auto_trade_pairs[7]==["xrpidr","oldidr","pendingidr"]

@pytest.mark.asyncio
async def test_poller_retains_protected_even_in_invalid_cache(monkeypatch):
    monkeypatch.setattr("workers.price_poller.asyncio.sleep",AsyncMock())
    u=LiquidUniverse()
    p=PricePoller(SimpleNamespace(subscribers={7:["oldnoiseidr"]},_liquid_universe=u,
        _get_protected_market_pairs=lambda:{"oldidr","pendingidr"}))
    p.invalid_pairs.add("oldidr")
    p._poll_single_pair=AsyncMock()
    await p._poll_all_pairs()
    assert {c.args[0] for c in p._poll_single_pair.call_args_list}=={"btcidr","oldidr","pendingidr"}

def test_sqlite_protection_distinguishes_open_and_pending_from_closed(tmp_path):
    db=Database(str(tmp_path/"risk.sqlite"))
    try:
        db.add_user(7,"paper","paper")
        tid=db.add_trade(7,"openidr","BUY",100,100,10000,0,"auto",.5,notes="[DRY RUN]")
        with db.get_connection() as c:
            c.execute("INSERT INTO pending_orders(order_id,pair,user_id,trade_type,limit_price,amount,total,status)"
                      " VALUES ('DRY-123456','pendingidr',7,'BUY',100,1,100,'PENDING')")
        assert db.get_exposure_pairs(7)=={"openidr","pendingidr"}
        db.close_trade(tid,sell_price=100)
        assert db.get_exposure_pairs(7)=={"pendingidr"}
        assert db.get_exposure_pairs(8)==set()
    finally:
        db.close()

def test_alert_rank_trims_old_candidates_but_keeps_flow_requirement():
    h=AlertHistory()
    h.set_ranked_pairs(["xrpidr"])
    assert h.decision("xrpidr",{"recommendation":"STRONG_BUY"})[0] is False
    h.set_ranked_pairs(["edenidr"])
    assert h.decision("xrpidr",{"recommendation":"STRONG_BUY"})[2]=="outside top 10 IDR"

@pytest.mark.asyncio
async def test_ml_menu_callback_uses_effective_message_without_starting_training(monkeypatch):
    monkeypatch.setattr(Config,"ADMIN_IDS",[7])
    bot=AdvancedCryptoBot.__new__(AdvancedCryptoBot)
    bot.ml_version="V2"
    bot._collect_normalized_training_data=Mock(return_value=([pd.DataFrame({"close":[1,2]})],["XRP"]))
    sent=SimpleNamespace(text="summary",edit_text=AsyncMock())
    effective=SimpleNamespace(reply_text=AsyncMock(return_value=sent))
    update=SimpleNamespace(message=None,effective_message=effective,effective_user=SimpleNamespace(id=7))
    await bot.retrain_ml(update,SimpleNamespace())
    effective.reply_text.assert_awaited_once()
    assert sent.edit_text.await_count==2
    assert any("Not enough data" in c.args[0] for c in sent.edit_text.call_args_list)
