# Advanced Bot Trade — ScalpWatch (notifikasi saja)

Paket Python independen, dibuat 26 Desember 2026. Bukan pengganti scalper
autotrade lama, bukan Radar Akumulasi dan bukan sinyal beli. Tidak memuat
order, wallet, API private Indodax, kredensial aktual, ML, website atau deployment.

## Pakai melalui Telegram

| Perintah | Kegunaan |
| --- | --- |
| `/scalpwatch SKYAI 1510 1680 bawah1510` | Mulai pantau: acuan 1510, target 1680, CL di bawah 1510 |
| `/scalpwatch SKYAI 1510 1680 1490` | Alternatif format angka: CL pada/di bawah 1490 |
| `/scalpwatch_list` | Daftar watch, status terakhir, harga dan timestamp ticker |
| `/scalpwatch_cancel SKYAI` | Batalkan watch aktif |
| `/scalpwatch_help` | Bantuan format |

Harga di IDR: angka positif, desimal titik, tanpa pemisah ribuan. Pair menerima
`SKYAI`, `SKYAI/IDR`, `SKYAI-IDR`, `SKYAI_IDR`. Entry adalah
harga referensi manual, bukan order dan bukan penantian entry. Target harus
di atas entry. Untuk CL numerik, CL harus lebih kecil dari entry; CL yang sama
dengan entry diperbolehkan hanya bila memakai kata `bawah` (strict).
Notifikasi pertama TARGET ketika last >= target atau CL ketika last < batas
strict / <= batas numerik. Watch menjadi terminal; buat watch baru secara
manual untuk melanjutkan. Tidak ada reset otomatis atau saran level harga.

Contoh input SKYAI hanya contoh yang diberikan Agung, bukan rekomendasi harga.
Harga 1510 tepat tidak memicu CL strict; 1509 memicu CL. Harga 1680 tepat
memicu TARGET (+11,26% perubahan harga kotor dari acuan, bukan profit aktual).
Trigger berikutnya hanya dinilai dari sampel baru setelah watch terdaftar,
tidak dari high/low candle 24 jam.

## Uji lokal offline (tidak ada token atau jaringan)

Ekstrak ZIP lalu masuk ke folder `advanced_bot_trade_scalpwatch`.
Python 3.9+ dirancang tanpa dependency pihak ketiga; diuji Python 3.12 dan
3.13 di Linux. Windows dirancang dapat menggunakan launcher `py -3`
dan locking Windows, tetapi belum diuji langsung.

```bash
python -m unittest discover -v
python -m scalpwatch
```

Perintah kedua adalah simulasi fixture SKYAI yang hanya mencetak ke terminal
dan menggunakan database temporary. Tidak mengirim Telegram, tidak melakukan
request Indodax. Bukti simulasi dan pengujian tersedia di `evidence/`.

## Jalur utama: integrasi ke bot Telegram yang sudah ada (tanpa token baru)

Repo `akwsa/advanced_crypto_bot` main dapat dibaca melalui konektor;
README mengonfirmasi ada scalper/autotrade dan Telegram lama. Nama repo
`advanced_bot_trade` tidak ditemukan secara persis. Tidak ada commit/push.
File referensi SYSTEM_MAP.md dan COMMAND_REFERENCE.md yang tercantum pada
README tidak dapat dibaca (404). Jadi wiring final ke dispatcher aktual
belum diklaim sudah selesai. Gunakan modul ini secara terisolasi, jangan
impor modul autotrade.

1. Salin folder `scalpwatch/` dan salin `config.json` sebagai
   `scalpwatch_config.json` ke lokasi aplikasi Python bot yang sudah ada.
2. Isi array `allowed_user_ids` secara lokal dengan ID numerik Telegram
   operator yang memang diizinkan (default kosong, fail closed).
   Tentukan path database khusus, di direktori privat yang persisten;
   jangan gunakan database order atau database Radar.
3. Di startup bot, buat satu instance adapter. Berikan fungsi
   `send_existing(chat_id, text)` yang memakai mekanisme pengiriman Telegram
   milik bot saat ini. Fungsi wajib synchronous, bounded timeout, raise jika
   pengiriman gagal, dan tidak melakukan order. Modul tidak perlu membaca
   token atau API key. Jika transport mengembalikan 429, raise
   `scalpwatch.http.TransportError(429, retry_after_seconds)` agar backoff
   server dipatuhi.
4. Daftarkan 4 command bernamespace pada dispatcher yang sudah ada. Hanya
   jalankan di chat private dengan ID dari update asli, sebelum command lama.
   Jangan mengambil owner ID dari isi pesan. Jangan jalankan dispatcher
   Telegram kedua dengan token yang sama. Jangan kirim ulang reply secara
   manual: adapter memasukkan reply dan alert ke outbox sendiri.
5. Pada shutdown panggil `watcher.stop()` agar worker dan lock dilepas.

Contoh wiring **sinkron** (nama adapter pengirim adalah placeholder untuk
fungsi existing, bukan klaim API repo aktual):

```python
from scalpwatch.config import Config
from scalpwatch.integration import IntegratedWatcher

cfg = Config.load("scalpwatch_config.json")
watcher = IntegratedWatcher(cfg, send_existing)
watcher.start()

# Di callback dispatcher existing, ambil data asli dari Message/Update:
handled = watcher.dispatch(
    chat_id, sender_id, message_text,
    chat_type=chat_type, update_id=telegram_update_id,
)
if handled:
    return  # tidak diteruskan ke scalper/autotrade lama

# Pada shutdown:
watcher.stop()
```

Untuk host async, jalankan `dispatch` dan `stop` melalui
`asyncio.to_thread` (Python 3.9+); jangan memblokir event loop. Adapter
pengirim synchronous dapat menjembatani coroutine pada loop host dengan
`asyncio.run_coroutine_threadsafe` dan `.result(timeout=...)`; jika timeout,
batalkan future, laporkan kegagalan dengan TransportError. Pastikan loop
masih aktif saat shutdown worker. Hanya satu runtime per database; lock OS
mencegah dua runtime paket pada path tersebut. Jangan memakai database di
network-share yang tidak menjamin SQLite locking.

## Jalur opsional: bot Telegram terpisah, hanya jika operator memilih

Tidak diperlukan jika integrasi existing dipilih. Tidak ada token dalam
paket atau permintaan agar mengirim token. Untuk Telegram sungguhan,
Bot API memerlukan autentikasi bot (bukan akun Indodax); token bot
terpisah yang sudah dimiliki operator hanya boleh disediakan secara
lokal melalui environment bernama `SCALPWATCH_TELEGRAM_BOT_TOKEN`.
Jangan simpan token di source, config, ZIP, log, command history, atau chat.
Gunakan private chat dan allowlist yang sudah diisi. Perintah
`python -m scalpwatch --config config.json --live` adalah opt-in operator.
Tanpa `--live`, selalu simulasi. Existing webhook tidak dihapus atau diubah:
standalone menolak bila webhook aktif. Jangan pakai token bot existing yang
masih menjalankan getUpdates/webhook. Satu database per bot; cursor update
tersimpan. Jika ID Telegram berubah setelah inaktivitas panjang, operator
perlu memeriksa offset (belum ada rotasi cursor otomatis). Restart data
normal tidak membutuhkan konfigurasi ulang.

## Data, kecepatan, dan reliabilitas

- Indodax hanya HTTPS GET `https://indodax.com/api/ticker_all`; satu request
  per siklus untuk seluruh pair IDR, bukan satu request per watch. Default
  polling 2 detik (sekitar 30 request/menit); minimal 1 detik pada config.
  Batas publik dokumentasi 180 request/menit; anggaran IP bersama bot lama
  perlu dipertimbangkan oleh operator. Tidak mengklaim feed tick-by-tick.
- Market, pengiriman dan (standalone saja) input Telegram pada worker
  berbeda. HTTP timeout pasar 5 detik; retry exponential dan Retry-After
  429 dihormati; tidak memakai harga cache untuk trigger saat fetch gagal.
- Timestamp ticker wajib valid dan maksimal berumur 15 detik (toleransi
  future 5 detik); dukung detik maupun ms. Timestamp mundur atau sebelum
  registrasi ditolak. Timestamp ini waktu respons bursa, **bukan** waktu
  transaksi last yang dijamin segar: koin illiquid bisa lama tidak diperdagangkan.
- Pair wajib terlihat dan memiliki quote segar sebelum registrasi. Data basi
  atau tidak ada tidak dianggap target/CL. Daftar watch menunjukkan harga
  terakhir dan label BASI ketika melewati TTL.
- Watch dan outbox disimpan atomik di SQLite WAL. Trigger terminal hanya
  dibuat sekali per watch meskipun polling diulang/restart. Cancellation
  dan isolasi per Telegram user diberlakukan. Tidak boleh ada dua watch
  aktif untuk pair sama pada user yang sama. Command replay menggunakan
  update_id bila disediakan host.
- Pending alert/reply dikirim ulang setelah error dan tetap ada setelah
  restart. Telegram API tidak menawarkan idempotency key sendMessage;
  respons hilang setelah server menerima pesan bisa menyebabkan duplikasi
  pengiriman (at-least-once), walaupun event SQLite unik. Pesan mencantumkan
  ID watch dan timestamp untuk mengenali duplikasi dan keterlambatan.
- Tidak ada jaminan mendeteksi sentuhan harga singkat di antara dua poll,
  downtime, atau gap jaringan. Last price bukan quote eksekusi; slippage,
  spread, fee, dan fill tidak dimodelkan. Alert dapat tertunda oleh API,
  long outage, atau antrean Telegram.
- File persisten harus privat; DB mengandung watch dan ID chat, bukan token.
  Backup dilakukan pada saat aplikasi berhenti atau memakai SQLite backup API,
  bukan menyalin file utama sambil WAL aktif. Tidak ada auto-retention/purge
  historis; operator mengelola retensi apabila diperlukan.
- Default konfigurasi live tidak dapat dipakai karena allowlist kosong.
  Tidak ada alert live yang diaktifkan dalam penyerahan ini.
- Keputusan terbuka: wiring spesifik dispatcher existing, allowlist operator,
  jalur runtime bot serta anggaran polling bersama. Tidak ada deployment.

## Referensi kontrak API yang diperiksa 26 Desember 2026

- Indodax Public REST API: https://github.com/btcid/indodax-official-api-docs/blob/master/Public-RestAPI.md
- Telegram Bot API: https://core.telegram.org/bots/api
- README repo yang dapat dibaca: https://github.com/akwsa/advanced_crypto_bot/blob/main/README.md

Verifikasi dilakukan dengan fixture dan mock transport; bukan live request pasar
atau Telegram. Tidak ada perubahan pada repo, deployment existing, staging Radar,
atau order.
