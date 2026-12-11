"""Drawdown math for verified paper-ledger epochs; no APIs or order side effects."""
from math import fsum, isfinite


class PaperLedgerNeedsReview(ValueError):
    """The imported or legacy history cannot safely seed a paper ledger."""


def is_paper_trade(row):
    return (str(row.get("signal_source") or "").lower() == "manual_dryrun"
            or str(row.get("notes") or "").lstrip().upper().startswith("[DRY RUN]"))


def finite_number(value, *, positive=False):
    if isinstance(value, bool):
        raise ValueError("invalid ledger number")
    n = float(value)
    if not isfinite(n) or (positive and n <= 0):
        raise ValueError("invalid ledger number")
    return n


def allocated_entry_fee(row, quantity):
    amount = finite_number(quantity, positive=True)
    price = finite_number(row["price"], positive=True)
    fee = finite_number(row.get("fee") or 0)
    if fee < 0:
        raise ValueError("negative entry fee")
    if not fee:
        return 0.0
    original_total = finite_number(row["original_total"], positive=True)
    return fee * min(1.0, price * amount / original_total)


def calculate_paper_equity(state, rows, get_mark):
    base = finite_number(state["base_equity"], positive=True)
    realized = finite_number(state["realized_pnl"])
    changes = []
    for row in rows:
        if not is_paper_trade(row) or str(row["type"]).upper() != "BUY":
            raise PaperLedgerNeedsReview("unclassifiable paper position")
        amount = finite_number(row["amount"], positive=True)
        entry = finite_number(row["price"], positive=True)
        mark = finite_number(get_mark(row["pair"]), positive=True)
        changes.append((mark - entry) * amount - allocated_entry_fee(row, amount))
    return finite_number(fsum([base, realized, *changes]))
