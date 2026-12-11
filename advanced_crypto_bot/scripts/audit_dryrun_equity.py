"""Inspect a paper account without sending orders or changing its SQLite database."""
import argparse
import json
from pathlib import Path
import sqlite3

from autotrade.paper_equity import is_paper_trade


def inspect(db_path, user_id):
    uri = Path(db_path).resolve().as_uri() + "?mode=ro"
    with sqlite3.connect(uri, uri=True) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        user = db.execute("SELECT balance,last_active FROM users WHERE user_id=?", (user_id,)).fetchone()
        peak = db.execute("SELECT equity_peak,last_updated FROM drawdown_state WHERE user_id=?", (user_id,)).fetchone()
        rows = [dict(t) for t in db.execute("""
            SELECT type,signal_source,notes,status,total,profit_loss,realized_profit_loss,opened_at,closed_at
            FROM trades WHERE user_id=?
        """, (user_id,))]
        paper = [r for r in rows if is_paper_trade(r)]
        realized = sum(float(r["realized_profit_loss"] or 0) for r in paper)
        opened = [r for r in paper if r["status"] == "OPEN"]
        has_v2 = db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='paper_drawdown_ledger'"
        ).fetchone()
        v2 = db.execute(
            "SELECT base_equity,realized_pnl,equity_peak FROM paper_drawdown_ledger WHERE user_id=?",
            (user_id,),
        ).fetchone() if has_v2 else None
        return {
            "recorded": dict(user) if user else None,
            "legacy_peak": dict(peak) if peak else None,
            "active_paper_epoch": dict(v2) if v2 else None,
            "retained_paper_open": len(opened),
            "retained_paper_closed": sum(r["status"] == "CLOSED" for r in paper),
            "retained_paper_notional": sum(float(r["total"] or 0) for r in opened),
            "retained_paper_realized_pnl": realized,
            "other_or_unclassified_rows": len(rows) - len(paper),
            "warning": "Retained trade history is not sufficient proof of lifetime balance, peak or realized profit.",
        }


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--db", required=True, type=Path)
    p.add_argument("--user-id", required=True, type=int)
    a = p.parse_args()
    print(json.dumps(inspect(a.db, a.user_id), indent=2))
