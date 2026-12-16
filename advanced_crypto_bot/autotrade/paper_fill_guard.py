# Tujuan: Shared price checks for simulated limit fills.
# Caller: DryRun entry and offline historical replay.
# Dependensi: Python standard library.
# Main Functions: buy_within_limit.
# Side Effects: none.
"""Pure simulated BUY limit rules; does not access the exchange."""

import math


def buy_within_limit(price, limit):
    """Both prices must be finite and positive; even one tick above fails."""
    try:
        return all(math.isfinite(v) and v > 0 for v in (price, limit)) and price <= limit
    except (TypeError, ValueError, OverflowError):
        return False
