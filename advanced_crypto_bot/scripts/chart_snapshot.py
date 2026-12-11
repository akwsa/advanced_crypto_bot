"""Draw a candle window and the detector's own overlays as a standalone SVG."""
from html import escape


def render(pair, bars, result):
    if not bars:
        raise ValueError("cannot draw an empty chart")
    bars = bars[-81:]
    lo, hi = min(b.l for b in bars), max(b.h for b in bars)
    pad = max(.06*(hi-lo), .001*hi)
    lo, hi = lo-pad, hi+pad
    left, right, top, bottom = 52, 830, 88, 430
    dx = (right-left) / len(bars)
    x = lambda i: left+(i+.5)*dx
    y = lambda p: bottom-(p-lo)/(hi-lo)*(bottom-top)
    parts = ['<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 930 490" role="img">',
             f'<title>{escape(pair)} - chart observasi 15 menit</title>',
             '<defs><clipPath id="plot"><rect x="52" y="88" width="778" height="342"/></clipPath></defs>',
             '<rect width="930" height="490" rx="12" fill="#101620"/>',
             f'<text x="52" y="40" fill="#f3f5f7" font-family="sans-serif" font-size="24">{escape(pair)} · 15 menit</text>',
             f'<text x="52" y="64" fill="#adb9c9" font-family="sans-serif" font-size="14">{escape(result.get("pattern", "Tidak ada pola"))} · {escape(result["status"])} · Observasi, bukan order</text>']
    for i in range(6):
        price=lo+(hi-lo)*i/5
        parts.append(f'<path d="M{left} {y(price):.2f}H{right}" stroke="#273347"/>')
        parts.append(f'<text x="839" y="{y(price)+4:.2f}" fill="#adb9c9" font-family="sans-serif" font-size="12">{price:,.6g}</text>')
    parts.append('<g clip-path="url(#plot)">')
    for kind,color in (("resistance","#e9799e"),("support","#43bda5")):
        for z in result.get(kind, []):
            zl, zh = max(lo, z["low"]), min(hi, z["high"])
            if zl < zh:
                parts.append(f'<rect x="{left}" y="{y(zh):.2f}" width="{right-left}" height="{y(zl)-y(zh):.2f}" fill="{color}" opacity=".14"/>')
    for i,b in enumerate(bars):
        color="#5bd6aa" if b.c >= b.o else "#f88794"
        parts.append(f'<path d="M{x(i):.2f} {y(b.h):.2f}V{y(b.l):.2f}" stroke="{color}"/>')
        parts.append(f'<rect x="{x(i)-.31*dx:.2f}" y="{y(max(b.c,b.o)):.2f}" width="{.62*dx:.2f}" height="{max(1,abs(y(b.c)-y(b.o))):.2f}" fill="{color}"/>')
    if "upper" in result:
        start=next(i for i,b in enumerate(bars) if b.ts == result["start_ts"])
        for a,b in (result["upper"],result["lower"]):
            parts.append(f'<path d="M{x(start):.2f} {y(a):.2f}L{x(len(bars)-1):.2f} {y(b):.2f}" stroke="#f5c46c" stroke-width="2" stroke-dasharray="6 4"/>')
    parts.append('</g><text x="52" y="464" fill="#adb9c9" font-family="sans-serif" font-size="13">Indodax · Candle tertutup · Hijau: support  |  Merah muda: resistance  |  Kuning: batas pola</text></svg>')
    return "\n".join(parts)
