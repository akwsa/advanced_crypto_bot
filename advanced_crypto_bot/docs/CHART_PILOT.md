# Chart pattern pilot: XRP/IDR and EDEN/IDR

This pilot is deliberately outside the bot entry points. It uses public
Indodax OHLC data; it does not read credentials, change the Telegram service,
or create exchange orders. Run it from `advanced_crypto_bot`:

```powershell
py -m unittest discover -s tests -p 'test_chart_patterns.py' -v
py scripts/chart_replay.py --days 90 --end 2026-12-11T14:00:00+00:00 --cost-bps 83.22 --audit-db chart-pilot.sqlite --chart-dir chart-pilot
```

Use `python3` instead of `py` on Linux. Output includes JSON on stdout, optional
SVG charts and an optional separate SQLite audit file. The threshold of 1.5x
median volume, slope, and price tolerance is fixed before replay. The prior
15m candles alone determine the geometry. Both sides of each pivot must be
known; the 1h filter uses only closed candles. Candle gaps fail closed. Fixed
holding period: eight 15-minute candles, open of the next candle for entry,
close of the eighth for exit. Only one hypothetical position at a time per
pair. SELL measures subsequent downside, not profit from shorting spot.
The unfiltered comparison uses the same pattern, horizon and cost, but drops
the volume and trend confirmations. 83.22 bps is an assumption, not a fee
quote: 63.22 bps fees plus a 20 bps buffer for spread/slippage.

This does **not** test the existing ML strategy or historical 5/15/60m trade
flow: the public candle API does not contain aggressor-side transactions.
Keep the production notification gate unchanged. To evaluate the combination
later, capture timestamped decisions from the existing Top-10 collector before
enabling anything. Test with real transaction coverage and costs; a small or
negative sample does not justify live promotion. No FVG or interactive
dashboard is implemented in this pilot.

## Live-data shadow observer (no Telegram, no orders)

If the bot's Python dependencies are installed, start a **separate** collector
from the project directory (never via the production bot service):

```powershell
py scripts/chart_shadow.py --rounds 180 --audit-db chart-shadow.sqlite
```

It reuses the production Top-10 ranking, overlapping public trade pages and
strict 5/15/60-minute order-flow confirmation rules. Candle and transaction
evidence go into SQLite, one decision per pair and candle close. A
`would_notify` result is research evidence only, not a notification. It can
take over an hour of continuous collection to have usable order-flow data.
No record outside the closed-candle refresh window is expected.

## Grafik di Telegram

Kirim `/chart XRP` atau `/chart EDEN` ke bot yang sudah memberi Anda akses.
Bot membalas dengan PNG candle 15 menit, zona support/resistance, status
pola, dan waktu candle terakhir (WIB). Grafik memakai candle tertutup
dari API publik. Jika data kurang lengkap, bot memberi tahu tanpa gambar.
Ini bukan perintah order atau konfirmasi arus transaksi 5/15/60 menit.
Tidak ada pengiriman grafik otomatis.
