"""Pure parsing, validation and price thresholds (long/reference only)."""
import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

PAIR = re.compile(r"[a-z0-9]{1,24}_idr\Z")
PRICE = re.compile(r"[0-9]{1,18}(?:\.[0-9]{1,12})?\Z")


def pair_id(value):
    value = value.strip().lower()
    if value.endswith("/idr") or value.endswith("-idr"):
        value = value[:-4] + "_idr"
    elif "_" not in value:
        # Bare asset code is more useful than guessing a concatenated ticker.
        value += "_idr"
    if not PAIR.fullmatch(value):
        raise ValueError("Pair harus aset IDR, misalnya SKYAI atau SKYAI/IDR.")
    return value


def price(value):
    value = str(value)
    if not PRICE.fullmatch(value):
        raise ValueError("Harga positif, gunakan titik desimal tanpa pemisah ribuan.")
    try:
        result = Decimal(value)
    except InvalidOperation:
        raise ValueError("Harga tidak valid.") from None
    if not result.is_finite() or result <= 0:
        raise ValueError("Harga harus positif.")
    return result


def display(value):
    return format(Decimal(value), "f")


@dataclass(frozen=True)
class WatchSpec:
    pair: str
    entry: Decimal
    target: Decimal
    cl: Decimal
    strict_cl: bool


@dataclass(frozen=True)
class Quote:
    pair: str
    last: Decimal
    timestamp: float


def parse_watch(text):
    fields = text.split()
    if len(fields) == 5 and fields[3].lower() in ("bawah", "below", "<"):
        fields = fields[:3] + ["<" + fields[4]]
    if len(fields) != 4:
        raise ValueError("Format: /scalpwatch SKYAI 1510 1680 bawah1510")
    symbol, entry, target, limit = fields
    strict = False
    for prefix in ("bawah", "below", "<"):
        if limit.lower().startswith(prefix):
            strict, limit = True, limit[len(prefix):]
            break
    spec = WatchSpec(pair_id(symbol), price(entry), price(target), price(limit), strict)
    if spec.target <= spec.entry:
        raise ValueError("Target harus di atas entry.")
    if spec.cl > spec.entry or (spec.cl == spec.entry and not spec.strict_cl):
        raise ValueError("CL harus di bawah entry, atau gunakan bawahENTRY untuk CL ketat.")
    return spec


def outcome(spec, last):
    if last >= spec.target:
        return "TARGET"
    if last < spec.cl or (last == spec.cl and not spec.strict_cl):
        return "CL"
    return None


def gross_change(entry, last):
    return f"{(last / entry - 1) * 100:+.2f}%"
