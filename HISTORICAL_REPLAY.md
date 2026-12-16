# Replay historis Indodax (DryRun terpisah)

Benchmark bergaya AI-Trader: pakai **aliran data yang sama** untuk strategi bot
yang sinyalnya sudah direkam, strategi yang sama dengan review BUY, dan saldo diam.
Ini tidak menyalin kode HKUDS, tidak menjalankan pipeline live, tidak membaca database
produksi, tidak memanggil model, dan tidak mengirim order maupun Telegram.

Dari root repo:
~~~sh
python -m advanced_crypto_bot.scripts.historical_replay --events market-history.jsonl --capital 10000000 --stake 1250000
python -m advanced_crypto_bot.scripts.historical_replay --candles market-candles.jsonl
~~~

## Format input

JSONL, satu objek per baris. Semua timestamp Unix UTC **detik**, urut berdasarkan
waktu data benar-benar diterima. Jangan isi timestamp buatan yang memundurkan
sinyal, keputusan reviewer, atau snapshot ke waktu sebelum sebenarnya diketahui.
Contoh sintetis, bukan data bursa:

~~~jsonl
{"type":"signal","ts":1700000000,"pair":"BTCIDR","id":"btc-01","action":"BUY","limit":100000}
{"type":"review","ts":1700000001,"id":"btc-01","allow":true}
{"type":"book","ts":1700000002,"book_ts":1700000002,"pair":"BTCIDR","bids":[[99700,20]],"asks":[[99900,20]]}
{"type":"signal","ts":1700000010,"pair":"BTCIDR","id":"btc-02","action":"SELL"}
{"type":"book","ts":1700000011,"book_ts":1700000011,"pair":"BTCIDR","bids":[[101000,20]],"asks":[[101200,20]]}
~~~

Ekspor sinyal BUY/STRONG_BUY sebagai BUY, SELL/STRONG_SELL sebagai SELL. Gunakan
limit yang benar-benar diputuskan bot pada saat itu, bukan harga terbaik setelahnya.
Reviewer bersifat **opsional dan offline**: ekspor keputusan apa adanya (timestamp
waktu jawab). Tanpa keputusan BUY yang tersedia sebelum kedaluwarsa, skenario
review tidak masuk posisi. SELL tetap jalan di kedua skenario. CLI tidak memiliki
adapter AI eksternal. Book adalah bid/ask berjenjang berisi [harga IDR, kuantitas coin].
Setiap skenario mempunyai saldo, order tertunda dan posisi sendiri. Tidak ada short,
leverage, deposisi atau penggunaan saldo di luar anggaran.

## Asumsi dan interpretasi

- BUY hanya boleh terisi pada snapshot **lebih baru** dari order, dengan semua
  level yang dipakai memenuhi limit sesudah buffer. Depth kurang berarti menunggu;
  model konservatif ini tidak menebak antrean maker atau mencatat partial fill.
- Default asumsi simulasi per sisi: 30 bps beli, 50 bps jual, 10 bps buffer.
  Ganti untuk eksperimen; angka ini bukan tarif real-time. Spread sudah tercermin
  dalam sisi harga bid/ask dan bukan dipotong dua kali.
- Order berumur maksimal 300 detik; snapshot diterima maksimal 5 detik setelah
  waktu book. Posisi terbuka dinilai berdasarkan bid yang cukup untuk ukuran posisi;
  bila tidak bisa dinilai, equity akhir bisa null dan drawdown ditandai tidak lengkap.
  Drawdown hanya dari pengamatan yang tersedia, bukan satu bukti risiko maksimum nyata.
- Hasil simulasi bukan klaim profit. Laporan mencakup laba terealisasi, saldo,
  ekuitas bila ada data, drawdown teramati, serta order/fill. Algoritme legacy yang
  menghasilkan sinyal tidak diputar ulang; input adalah hasil keputusan yang direkam.
- Mode candle hanya melaporkan jumlah candle dan celah seri, **tanpa transaksi**.
  Baris: pair, close_ts, interval_sec, open, high, low, close. Tambahkan --chart-signals dengan volume dan candle 15m untuk memutar ulang aturan observer chart, bukan AutoTrade. Untuk studi pola
  XRP/EDEN berbasis candle ada pilot advanced_crypto_bot/scripts/chart_replay.py (hasilnya hanya indikatif).
- Agar hasil bisa dibandingkan, simpan hash file input dan argumen, gunakan
  periode terpisah untuk kalibrasi dan evaluasi, dan jangan isi histori yang
  hilang dengan quote bursa saat ini.

Contoh siap jalan: tambahkan --events advanced_crypto_bot/tests/fixtures/historical_replay_demo.jsonl ke perintah replay.

Tes regresi:
~~~sh
python -m unittest discover -s advanced_crypto_bot/tests -p test_historical_replay.py
~~~
