"""On-demand Telegram chart from closed public Indodax candles."""
import asyncio
from datetime import datetime, timedelta, timezone
from io import BytesIO
import logging
from threading import Lock
import time

from scripts.chart_replay import load
from signals.chart_patterns import analyze

logger = logging.getLogger("crypto_bot")
WIB = timezone(timedelta(hours=7))
ALIASES = {alias: asset for asset in ("XRP", "EDEN")
           for alias in (asset, asset+"IDR", asset+"/IDR", asset+"_IDR")}
STATUS = {
    "NO_PATTERN": "Tidak ada pola terdeteksi",
    "FORMING": "Pola sedang terbentuk",
    "INVALIDATED": "Pola batal",
    "BREAKOUT_UNCONFIRMED": "Breakout belum terkonfirmasi",
    "CANDLE_CONFIRMED": "Breakout terkonfirmasi oleh candle",
}
PATTERNS = {"ASCENDING_TRIANGLE": "Ascending triangle", "RISING_WEDGE": "Rising wedge"}
_locks = {asset: Lock() for asset in ("XRP", "EDEN")}
_render_lock = Lock()
_cache = {}


def _plot(asset, bars, result):
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure
    from matplotlib.patches import Patch, Rectangle

    fig = Figure(figsize=(10, 5.4), dpi=135, facecolor="#111827", layout="constrained")
    canvas = FigureCanvasAgg(fig)
    ax = fig.add_subplot(facecolor="#111827")
    lo, hi = min(b.l for b in bars), max(b.h for b in bars)
    span = max(hi-lo, hi*.002)
    ax.set(xlim=(-1, len(bars)), ylim=(lo-.08*span, hi+.08*span))
    ax.set_axisbelow(True)
    ax.grid(axis="y", color="#334155", alpha=.65)
    for key, color in (("support", "#35b99b"), ("resistance", "#f076a3")):
        for zone in result[key]:
            ax.axhspan(zone["low"], zone["high"], color=color, alpha=.15, linewidth=0)
    for i, b in enumerate(bars):
        color = "#55d6a6" if b.c >= b.o else "#fa8594"
        ax.vlines(i, b.l, b.h, color=color, linewidth=.8)
        ax.add_patch(Rectangle((i-.31, min(b.o,b.c)), .62, max(abs(b.c-b.o), span*.0015),
                               linewidth=0, color=color))
    if "upper" in result:
        start = next(i for i,b in enumerate(bars) if b.ts == result["start_ts"])
        for line in (result["upper"], result["lower"]):
            ax.plot((start, len(bars)-1), line, "--", color="#f5c46c", linewidth=1.5)
    ticks = sorted({round(i*(len(bars)-1)/4) for i in range(5)})
    ax.set_xticks(ticks, [datetime.fromtimestamp(bars[i].ts,WIB).strftime("%d/%m %H:%M") for i in ticks])
    ax.set_xlabel("WIB", color="#b9c5d5")
    ax.set_ylabel("IDR", color="#b9c5d5")
    ax.ticklabel_format(axis="y", style="plain", useOffset=False)
    ax.tick_params(colors="#cbd5e1", labelsize=9)
    for spine in ax.spines.values():
        spine.set_color("#334155")
    ax.set_title(f"{asset}/IDR  |  15 menit  |  {STATUS[result['status']]}",
                 color="#f1f5f9", loc="left", pad=14)
    ax.legend(handles=[Patch(color="#35b99b",alpha=.5,label="Support"),
                       Patch(color="#f076a3",alpha=.5,label="Resistance")],
              loc="best", facecolor="#1e293b", labelcolor="#e2e8f0", fontsize=8)
    stream = BytesIO()
    canvas.print_png(stream)
    return stream.getvalue()


def chart_photo(asset, now=None):
    """Coalesce repeated requests for the same pair and closed candle."""
    now = int(time.time()) if now is None else now
    close_at = now // 900 * 900
    symbol = asset + "IDR"
    with _locks[asset]:
        cached = _cache.get(asset)
        if cached and cached[0] == close_at and now - cached[1] < 45:
            return cached[2:]
        bars = load(symbol, 15, close_at - 21*3600, close_at)[-81:]
        if len(bars) < 41 or not 0 <= close_at - bars[-1].ts - 900 <= 900:
            raise ValueError("stale or missing 15m candles")
        hours = load(symbol, 60, close_at - 5*86400, close_at)
        result = analyze(bars, hours)
        if result["status"] == "DATA_INCOMPLETE":
            raise ValueError("15m candles are not continuous")
        if result["ema50"] is None:
            raise ValueError("missing hourly context")
        with _render_lock:
            png = _plot(asset, bars, result)
        latest = datetime.fromtimestamp(bars[-1].ts+900,WIB).strftime("%d/%m/%Y %H:%M")
        pattern = PATTERNS.get(result.get("pattern"))
        caption = f"{asset}/IDR | Candle 15 menit tutup {latest} WIB\n"
        caption += (f"{pattern}: " if pattern else "") + STATUS[result["status"]]
        caption += "\nObservasi chart; bukan konfirmasi arus transaksi atau perintah order."
        _cache[asset] = (close_at, now, png, caption)
        return png, caption


async def handle_chart(bot, update, context):
    args = context.args or []
    asset = ALIASES.get(args[0].upper()) if len(args) == 1 else None
    if not asset:
        await bot._send_message(update, context, "Gunakan /chart XRP atau /chart EDEN.")
        return
    try:
        png, caption = await asyncio.wait_for(asyncio.to_thread(chart_photo, asset), timeout=38)
    except (OSError, TimeoutError, ValueError, TypeError, KeyError) as exc:
        logger.warning("Telegram chart unavailable for %s: %s", asset, type(exc).__name__)
        await bot._send_message(update, context,
                                f"Data chart {asset}/IDR belum lengkap atau belum diperbarui. Coba lagi sebentar.")
        return
    photo = BytesIO(png)
    photo.name = f"{asset.lower()}-idr-15m.png"
    await bot._send_photo(update, photo, caption=caption)
