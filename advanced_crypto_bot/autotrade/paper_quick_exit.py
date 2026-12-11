"""Paper-only full-position exit estimate from executable book depth."""
from dataclasses import dataclass
from math import fsum
from autotrade.paper_equity import allocated_entry_fee, finite_number

SELL_FEE_FLOOR = 0.005   # Conservative simulation assumption, not an exchange quote.
BUY_FEE_FLOOR = 0.003
PRICE_BUFFER = 0.001
MAX_SPREAD = 0.003
MAX_BID_DISTANCE = 0.0025
MIN_DEPTH_MULTIPLE = 3
MIN_QUOTE_SIZE = 25000
MIN_NET_RETURN = 0.002
MIN_NET_IDR = 100
MAX_BOOK_AGE = 5

@dataclass(frozen=True)
class PaperExit:
    reason: str
    amount: float = 0.0
    fill_price: float = 0.0
    net: float = 0.0
    net_fraction: float = 0.0

def evaluate_paper_exit(trade, book, now, configured_fee):
    try:
        if not book or book.get("pair") != trade["pair"]:
            return PaperExit("book_missing")
        age = finite_number(now) - finite_number(book["timestamp"])
        if not 0 <= age <= MAX_BOOK_AGE:
            return PaperExit("book_stale")
        amount = finite_number(trade["amount"], positive=True)
        entry = finite_number(trade["price"], positive=True)
        config_fee = finite_number(configured_fee)
        if not 0 <= config_fee < 0.1:
            return PaperExit("fee_invalid")
        levels = lambda s: [(finite_number(p, positive=True), finite_number(q, positive=True)) for p,q in book[s]]
        bids, asks = sorted(levels("bids"), reverse=True), levels("asks")
        if not bids or not asks:
            return PaperExit("book_empty")
        best_bid = bids[0][0]
        best_ask = min(p for p,_ in asks)
        if best_ask <= best_bid or (best_ask-best_bid) / best_bid > MAX_SPREAD:
            return PaperExit("spread")
        near = [(p,q) for p,q in bids if p >= best_bid*(1-MAX_BID_DISTANCE)]
        if fsum(q for _,q in near) < amount*MIN_DEPTH_MULTIPLE:
            return PaperExit("depth")
        remaining, fills = amount, []
        for p,q in near:
            sold = min(q, remaining)
            fills.append(sold*p)
            remaining -= sold
            if remaining <= 0:
                break
        if remaining > 0:
            return PaperExit("depth")
        proceeds = fsum(fills)*(1-PRICE_BUFFER)
        if min(entry*amount, proceeds) < MIN_QUOTE_SIZE:
            return PaperExit("below_pro_size")
        invested = entry*amount + max(allocated_entry_fee(trade,amount), entry*amount*max(BUY_FEE_FLOOR,config_fee))
        net = proceeds*(1-max(SELL_FEE_FLOOR,config_fee))-invested
        pct = net/invested
        if net < MIN_NET_IDR or pct < MIN_NET_RETURN:
            return PaperExit("net_below_floor",net=net,net_fraction=pct)
        return PaperExit("eligible",amount,proceeds/amount,net,pct)
    except (KeyError, TypeError, ValueError, OverflowError):
        return PaperExit("invalid_data")
