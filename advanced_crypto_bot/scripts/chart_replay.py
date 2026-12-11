"""Read-only pilot for XRP/IDR and EDEN/IDR. Run from the project directory."""
import argparse
from bisect import bisect_right
from datetime import datetime, timezone
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import sqlite3
from statistics import mean
import sys
from urllib.parse import urlencode
from urllib.request import Request, urlopen

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from signals.chart_patterns import Bar, analyze
from scripts.chart_snapshot import render

PAIRS = ("XRPIDR", "EDENIDR")
BASE = "https://indodax.com/tradingview/history_v2"


def load(symbol, tf, start, end, workers=1):
    if symbol not in PAIRS or tf not in (15, 60):
        raise ValueError("unsupported pilot pair or timeframe")
    rows = {}
    def fetch(left):
        right = min(left+7*86400, end)
        query = urlencode({"from":left,"to":right,"tf":tf,"symbol":symbol})
        request = Request(BASE+"?"+query, headers={"User-Agent":"indodax-chart-observer/1.0", "Accept":"application/json"})
        with urlopen(request, timeout=15) as response:
            payload = json.load(response)
        if not isinstance(payload, list):
            raise ValueError(f"{symbol}: invalid OHLC response")
        return payload

    with ThreadPoolExecutor(max_workers=workers) as pool:
        for payload in pool.map(fetch, range(start, end, 7*86400)):
            for r in payload:
                ts = int(r["Time"])
                if start <= ts and ts + tf*60 <= end:
                    b = Bar(ts, *(float(r[k]) for k in ("Open","High","Low","Close","Volume")))
                    if rows.setdefault(ts, b) != b:
                        raise ValueError(f"{symbol}: conflicting candles at {ts}")
    return [rows[k] for k in sorted(rows)]


def replay(bars, hours, *, start, friction_bps, use_filters=True):
    h_ends = [h.ts + 3600 for h in hours]
    events, busy_until = [], -1
    counts = {}
    last = None
    for i,b in enumerate(bars):
        if b.ts < start:
            continue
        j = bisect_right(h_ends, b.ts + 900)
        result = analyze(bars[max(0,i-80):i+1], hours[max(0,j-100):j])
        last = result
        status = result["status"]
        counts[status] = counts.get(status, 0)+1
        eligible = status == "CANDLE_CONFIRMED" or (not use_filters and status == "BREAKOUT_UNCONFIRMED")
        if not eligible or i <= busy_until:
            continue
        future = bars[i+1:i+9]
        if len(future) != 8 or any(f.ts != b.ts + 900*k for k,f in enumerate(future,1)):
            continue
        direction = result["direction"]
        # Enter no earlier than the next available bar, exit after 2h.
        # SELL is a forward downside diagnostic, not a short on spot.
        entry, exit_ = future[0].o, future[-1].c
        gross = direction * (exit_-entry)/entry
        false_break = any(direction*(f.c-result["breakout_level"]) <= 0 for f in future[:4])
        events.append(dict(ts=b.ts+900, pattern=result["pattern"], direction=direction,
                           entry=entry, exit=exit_, gross_pct=100*gross,
                           net_buy_pct=(100*(gross-friction_bps/10000) if direction == 1 else None),
                           false_break=false_break))
        busy_until=i+8
    buys = [r["net_buy_pct"] for r in events if r["direction"] == 1]
    sells = [r for r in events if r["direction"] == -1]
    return dict(candles=sum(counts.values()), states=counts, buy_count=len(buys),
                sell_count=len(sells), buy_net_mean_pct=mean(buys) if buys else None,
                buy_net_wins=sum(x>0 for x in buys), false_breaks=sum(r["false_break"] for r in events),
                sell_mean_downside_pct=mean(r["gross_pct"] for r in sells) if sells else None,
                last=last, events=events)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--days",type=int,default=90,choices=range(7,181))
    p.add_argument("--end",default=datetime.now(timezone.utc).isoformat(),help="ISO 8601 with timezone")
    p.add_argument("--cost-bps",type=float,default=83.22,help="Assumed total fees + spread/slippage in basis points")
    p.add_argument("--audit-db",type=Path,help="Optional dedicated SQLite file for replay evidence")
    p.add_argument("--chart-dir",type=Path,help="Write SVG snapshots of the latest confirmed setup, or latest bar")
    a=p.parse_args()
    end_dt=datetime.fromisoformat(a.end)
    if end_dt.tzinfo is None or not 0 <= a.cost_bps <= 1000:
        p.error("provide an explicit timezone and a valid cost")
    end=int(end_dt.timestamp())
    start=(end-a.days*86400)//900*900
    report={"start_utc":datetime.fromtimestamp(start,timezone.utc).isoformat(),
            "end_utc":end_dt.isoformat(),"assumed_cost_bps":a.cost_bps,
            "trade_flow_tested":False,"pairs":{}}
    for pair in PAIRS:
        bars=load(pair,15,start-86400,end,workers=4)
        hours=load(pair,60,start-6*86400,end,workers=4)
        if not bars or not hours:
            raise SystemExit(f"{pair}: API returned no usable history")
        metrics = replay(bars,hours,start=start,friction_bps=a.cost_bps)
        metrics["expected_candles"] = (end-start)//900
        baseline = replay(bars,hours,start=start,friction_bps=a.cost_bps,use_filters=False)
        metrics["unfiltered_breakout_baseline"] = {k: baseline[k] for k in (
            "buy_count","buy_net_mean_pct","buy_net_wins","sell_count","false_breaks"
        )}
        report["pairs"][pair] = metrics
        if a.chart_dir:
            a.chart_dir.mkdir(parents=True,exist_ok=True)
            chart_at = metrics["events"][-1]["ts"] if metrics["events"] else bars[-1].ts+900
            view = [b for b in bars if b.ts+900 <= chart_at][-81:]
            context = [h for h in hours if h.ts+3600 <= chart_at][-100:]
            (a.chart_dir/f"{pair}.svg").write_text(render(pair, view, analyze(view,context)), encoding="utf-8")
    if a.audit_db:
        with sqlite3.connect(a.audit_db) as conn:
            conn.execute("CREATE TABLE IF NOT EXISTS chart_replay_runs(id INTEGER PRIMARY KEY, payload TEXT NOT NULL)")
            conn.execute("INSERT INTO chart_replay_runs(payload) VALUES (?)",(json.dumps(report),))
    print(json.dumps(report,indent=2,allow_nan=False))


if __name__=="__main__":
    main()
