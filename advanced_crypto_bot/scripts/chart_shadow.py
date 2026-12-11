"""Observe chart/flow agreement without changing the production bot or sending alerts."""
import argparse
from dataclasses import asdict
import json
from pathlib import Path
import sqlite3
import time

if __package__:
    from .chart_replay import PAIRS, load
else:
    from chart_replay import PAIRS, load
from signals.telegram_alert_policy import AlertHistory, FEED_ERRORS, _get
from signals.telegram_order_flow import pair_key, summarize
from signals.chart_patterns import analyze
import requests


def evaluate(history, pair, chart, close_at, now):
    key = pair_key(pair)
    result = {"pair":pair,"chart":chart,"would_notify":False,"flow":None}
    if not 0 <= now-close_at <= 150:
        return dict(result, reason="candle decision is stale")
    if chart["status"] != "CANDLE_CONFIRMED":
        return dict(result, reason=chart["status"])
    recommendation = "STRONG_BUY" if chart["direction"] == 1 else "STRONG_SELL"
    allowed, _, reason = history.decision(pair, {"pair":pair,"recommendation":recommendation})
    if key in history.pages:
        try:
            result["flow"] = {m:{**asdict(w),"delta":w.delta} for m,w in
                              summarize(list(history.pages[key].values()),now).items()}
        except (ValueError, KeyError, OverflowError, TypeError):
            pass
    return dict(result, would_notify=allowed, reason=reason, recommendation=recommendation)


def observe(db, rounds):
    history = AlertHistory()
    pending = {}
    db.execute("""CREATE TABLE IF NOT EXISTS chart_shadow (
        pair TEXT, close_at INTEGER, observed_at INTEGER, payload TEXT,
        PRIMARY KEY(pair, close_at))""")
    with requests.Session() as session:
        for i in range(rounds):
            started=time.monotonic()
            try:
                ranked=history.update_rank(_get(session,"summaries"))
                for pair in PAIRS:
                    key=pair_key(pair)
                    if key in ranked:
                        try:
                            history.update_page(key,_get(session,f"trades/{key}"))
                        except FEED_ERRORS:
                            continue
            except FEED_ERRORS:
                pass  # Ranking staleness is also checked by AlertHistory.
            now=int(time.time())
            boundary=now//900*900
            if 15 <= now-boundary <= 150:
                for pair in PAIRS:
                    if db.execute("SELECT 1 FROM chart_shadow WHERE pair=? AND close_at=?",
                                  (pair,boundary)).fetchone():
                        continue
                    if (pair,boundary) not in pending:
                        try:
                            bars=load(pair,15,boundary-86400,boundary)
                            trend=load(pair,60,boundary-6*86400,boundary)
                            if not bars or bars[-1].ts+900 != boundary:
                                continue  # Exchange may still be publishing this candle.
                            pending[pair,boundary]=analyze(bars,trend)
                        except (OSError, ValueError, KeyError):
                            continue
                    obs_at=int(time.time())
                    result=evaluate(history,pair,pending[pair,boundary],boundary,obs_at)
                    db.execute("INSERT OR IGNORE INTO chart_shadow VALUES (?,?,?,?)",
                               (pair,boundary,obs_at,json.dumps(result,allow_nan=False)))
                    print(json.dumps(result,allow_nan=False),flush=True)
                db.commit()
                pending={k:v for k,v in pending.items() if k[1] == boundary}
            if i+1 < rounds:
                time.sleep(max(1, 60-(time.monotonic()-started)))


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--audit-db",type=Path,required=True)
    p.add_argument("--rounds",type=int,default=180,choices=range(1,1441))
    a=p.parse_args()
    with sqlite3.connect(a.audit_db) as db:
        observe(db,a.rounds)


if __name__=="__main__":
    main()
