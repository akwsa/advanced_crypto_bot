"""Closed-candle chart evidence. No exchange, notification or order side effects."""
from dataclasses import dataclass
from math import isfinite
from statistics import median


@dataclass(frozen=True)
class Bar:
    ts: int
    o: float
    h: float
    l: float
    c: float
    v: float

    def __post_init__(self):
        if not all(map(isfinite, (self.o, self.h, self.l, self.c, self.v))) or not (
            0 < self.l <= min(self.o, self.c) <= max(self.o, self.c) <= self.h and self.v >= 0
        ):
            raise ValueError("invalid candle")


def pivots(bars, radius=2):
    """A pivot can first appear after the two candles to its right close."""
    high, low = [], []
    for i in range(radius, len(bars) - radius):
        neighbours = [k for k in range(i-radius, i+radius+1) if k != i]
        if all(bars[i].h > bars[k].h for k in neighbours):
            high.append((i, bars[i].h))
        if all(bars[i].l < bars[k].l for k in neighbours):
            low.append((i, bars[i].l))
    return high, low


def zones(points, tolerance):
    groups = []
    for i, price in sorted(points, key=lambda p: p[1]):
        if groups and price - groups[-1][0][1] <= 2 * tolerance:
            groups[-1].append((i, price))
        else:
            groups.append([(i, price)])
    return [dict(low=min(p for _, p in g)-tolerance/2,
                 high=max(p for _, p in g)+tolerance/2,
                 touches=len(g), last=max(i for i, _ in g))
            for g in groups if len(g) >= 2]


def fit(points):
    a, b = points[0], points[-1]
    slope = (b[1] - a[1]) / (b[0] - a[0])
    return lambda i: a[1] + (i-a[0])*slope


def analyze(bars, trend=(), step=900):
    bars = bars[-81:]
    if len(bars) < 41 or any(b.ts-a.ts != step for a,b in zip(bars,bars[1:])):
        return dict(status="DATA_INCOMPLETE")
    prior, last = bars[:-1], bars[-1]
    atr = median(max(b.h-b.l, abs(b.h-a.c), abs(b.l-a.c))
                 for a,b in zip(prior[-15:-1], prior[-14:]))
    tolerance = max(.35*atr, .001*prior[-1].c)
    high, low = pivots(prior)
    resistance, support = zones(high, tolerance), zones(low, tolerance)
    result = dict(status="NO_PATTERN", resistance=resistance, support=support,
                  ema50=None, volume_ratio=None, direction=None)
    trend = [b for b in trend if b.ts + 3600 <= last.ts + step][-100:]
    if len(trend) >= 50 and all(b.ts-a.ts == 3600 for a,b in zip(trend,trend[1:])) and (
        last.ts + step - (trend[-1].ts + 3600) < 3600
    ):
        ema = sum(b.c for b in trend[:50]) / 50
        for b in trend[50:]:
            ema += (b.c-ema)*2/51
        result["ema50"] = ema
    if len(high) < 2 or len(low) < 2:
        return result
    highs, lows = high[-2:], low[-2:]
    start = max(highs[0][0], lows[0][0])
    end = len(prior)
    if end-start < 6 or end-start > 40 or min(highs[-1][0], lows[-1][0]) < end-24:
        return result
    upper, lower = fit(highs), fit(lows)
    opening, width = upper(start)-lower(start), upper(end)-lower(end)
    if not (tolerance < width < .85 * opening):
        return result
    rise_high = upper(end)-upper(start)
    rise_low = lower(end)-lower(start)
    if abs(rise_high) <= tolerance and rise_low > 2*tolerance:
        pattern, direction = "ASCENDING_TRIANGLE", 1
    elif rise_high > tolerance and rise_low > rise_high+tolerance:
        pattern, direction = "RISING_WEDGE", -1
    else:
        return result
    result.update(status="FORMING", pattern=pattern, direction=direction,
                  upper=[upper(start), upper(end)], lower=[lower(start), lower(end)],
                  start_ts=bars[start].ts, end_ts=last.ts)
    level = upper(end) if direction == 1 else lower(end)
    past_level = upper(end-1) if direction == 1 else lower(end-1)
    if any(b.c > upper(i)+tolerance or b.c < lower(i)-tolerance
           for i,b in enumerate(prior[start:], start)):
        return dict(result, status="INVALIDATED")
    if (last.c-level)*direction <= tolerance or (prior[-1].c-past_level)*direction > tolerance:
        return result
    volume = median(b.v for b in prior[-20:])
    ratio = last.v/volume if volume > 0 else None
    ema = result["ema50"]
    supported = ratio is not None and ratio >= 1.5 and ema is not None and (trend[-1].c-ema)*direction > 0
    return dict(result, status="CANDLE_CONFIRMED" if supported else "BREAKOUT_UNCONFIRMED",
                volume_ratio=ratio, breakout_level=level)
