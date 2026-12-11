import asyncio
from threading import Event

import pytest

from signals import telegram_alert_policy as policy

NOW = 1800000000


def rankings():
    return {"tickers": {**{f"pair{i}_idr": {"vol_idr": 100-i} for i in range(14)},
                        "btc_usdt": {"vol_idr": 500_000}}}


def rows(side="buy"):
    other = "sell" if side == "buy" else "buy"
    return [{"tid": str(i), "date": NOW-60*i, "type": side if i % 3 else other,
             "price": "1000", "amount": "1"} for i in range(1, 66)]


def fresh(side="buy"):
    state = {"steady": 0}
    h = policy.AlertHistory(clock=lambda: NOW, steady=lambda: state["steady"])
    h.update_rank(rankings())
    h.update_page("pair0idr", rows(side))
    return state, h


def test_top10_uses_24h_idr_volume_excludes_non_idr():
    assert policy.choose_top_pairs(rankings()) == tuple(f"pair{i}idr" for i in range(10))
    with pytest.raises(ValueError):
        policy.choose_top_pairs({"tickers": {"btc_usdt": {"vol_idr": 99}}})


@pytest.mark.parametrize(("side", "label"), [("buy", "STRONG_BUY"), ("sell", "STRONG_SELL")])
def test_top_pair_requires_matching_history_and_display(side, label):
    _, h = fresh(side)
    sig = {"pair":"PAIR0/IDR", "recommendation":label, "display_recommendation":label}
    allow, summary, why = h.decision("PAIR0_IDR", sig)
    assert allow and all(word in summary for word in ("5m", "15m", "60m", "Top 10"))
    for overrides in ({"recommendation":"HOLD"}, {"display_recommendation":"PANTAU"},
                      {"duplicate_filtered":True}, {"execution_allowed":False},
                      {"pair":"PAIR1/IDR"}):
        assert not h.decision("pair0idr", dict(sig, **overrides))[0]
    assert not h.decision("pair10idr", {"recommendation":label})[0]
    opposite = "STRONG_SELL" if side == "buy" else "STRONG_BUY"
    assert not h.decision("pair0idr", {"recommendation":opposite})[0]


def test_snapshot_cap_requires_overlapping_pages():
    h = policy.AlertHistory(clock=lambda: NOW, steady=lambda: 0)
    h.update_rank(rankings())
    t = rows()
    h.update_page("pair0idr", t[25:])
    h.update_page("pair0idr", t[:30])
    assert h.decision("pair0idr", {"recommendation":"STRONG_BUY"})[0]
    disjoint = [dict(r, tid="new"+r["tid"]) for r in t[:20]]
    h.update_page("pair0idr", disjoint)
    assert "incomplete" in h.decision("pair0idr", {"recommendation":"STRONG_BUY"})[2]


def test_rank_change_and_staleness_fail_closed():
    clock,h=fresh()
    clock["steady"] = policy.MAX_AGE + 1
    assert "rank" in h.decision("pair0idr", {"recommendation":"STRONG_BUY"})[2]
    h.update_rank(rankings())
    assert "trade update" in h.decision("pair0idr", {"recommendation":"STRONG_BUY"})[2]
    new = rankings()
    new["tickers"]["pair0_idr"]["vol_idr"]=0
    h.update_rank(new)
    assert "outside" in h.decision("pair0idr", {"recommendation":"STRONG_BUY"})[2]
    assert "pair0idr" not in h.pages


def test_live_collector_uses_only_public_calls_and_only_ranked_pairs(monkeypatch):
    _, h = fresh()
    paths = []
    monkeypatch.setattr(policy, "history", h)
    monkeypatch.setattr(policy, "_get", lambda session, path: (
        paths.append(path), rankings() if path=="summaries" else rows()
    )[1])
    policy._collect_round(Event())
    assert paths == ["summaries"] + [f"trades/pair{i}idr" for i in range(10)]
    okay, _ = asyncio.run(policy.check_automatic_signal_alert("pair0idr", {"recommendation":"STRONG_BUY"}))
    assert okay
